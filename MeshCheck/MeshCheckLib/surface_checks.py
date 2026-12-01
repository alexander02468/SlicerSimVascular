"""
Surface checks

"""

from dataclasses import dataclass
from typing import Any

from vtkmodules import vtkCommonCore
import vtkmodules.vtkCommonDataModel as vtkCommonDataModel
import vtkmodules.vtkFiltersCore as vtkFiltersCore
import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkFiltersExtraction import vtkExtractSelection

from . import check


@dataclass(frozen=True)
class OpenEdgeCheck(check.Check):
    """
    Checks for open edges, i.e. edges that are connected only on one face.

    """

    definition = check.CheckDefinition(
        id="Open Boundary Surface Check",
        mesh_type=check.MeshType.SURFACE,
        param_types=None,
    )

    @classmethod
    def run(
        cls, vtk_dataset: vtkCommonDataModel.vtkDataSet, params: tuple[Any] | None
    ) -> check.CheckResult:
        cls.validate_params(params)
        if not isinstance(vtk_dataset, vtkCommonDataModel.vtkPolyData):
            raise check.CheckException(
                f"vtk of type {type(vtk_dataset)} is not of type vtkPolyData"
            )
        featureEdges = vtkFiltersCore.vtkFeatureEdges()
        featureEdges.SetInputData(vtk_dataset)
        featureEdges.BoundaryEdgesOn()
        featureEdges.FeatureEdgesOff()
        featureEdges.ManifoldEdgesOff()
        featureEdges.NonManifoldEdgesOff()
        featureEdges.ColoringOff()
        featureEdges.Update()

        if featureEdges.GetOutput().GetNumberOfCells() == 0:
            return check.CheckResult(check.CheckStatus.PASSED, None)
        else:
            return check.CheckResult(check.CheckStatus.FAILED, featureEdges.GetOutput())


@dataclass(frozen=True)
class NonManifoldEdgeCheck(check.Check):
    """
    Checks for non-manifold edges (Edges that are shared by 3 polygons)

    """

    definition = check.CheckDefinition(
        id="Non-manifold Surface Check",
        mesh_type=check.MeshType.SURFACE,
        param_types=None,
    )

    @classmethod
    def run(
        cls, vtk_dataset: vtkCommonDataModel.vtkDataSet, params: tuple[Any] | None
    ) -> check.CheckResult:
        cls.validate_params(params)
        if not isinstance(vtk_dataset, vtkCommonDataModel.vtkPolyData):
            raise check.CheckException(
                f"vtk of type {type(vtk_dataset)} is not of type vtkPolyData"
            )
        featureEdges = vtkFiltersCore.vtkFeatureEdges()
        featureEdges.SetInputData(vtk_dataset)
        featureEdges.BoundaryEdgesOff()
        featureEdges.FeatureEdgesOff()
        featureEdges.ManifoldEdgesOff()
        featureEdges.NonManifoldEdgesOn()
        featureEdges.ColoringOff()
        featureEdges.Update()

        if featureEdges.GetOutput().GetNumberOfCells() == 0:
            return check.CheckResult(check.CheckStatus.PASSED, None)
        else:
            return check.CheckResult(check.CheckStatus.FAILED, featureEdges.GetOutput())


@dataclass(frozen=True)
class IsolatedSurfaceCheck(check.Check):
    """
    Checks if there are any surfaces that are isolated using a connectivity filter. If there are multiple surfaces
    the surface IDs are numbered and labeled according to vtk.ConnectivityFilter
    """

    definition = check.CheckDefinition(
        id="Isolated Surface Check",
        mesh_type=check.MeshType.SURFACE,
        param_types=None,
    )

    @classmethod
    def run(
        cls, vtk_dataset: vtkCommonDataModel.vtkDataSet, params: tuple[Any] | None
    ) -> check.CheckResult:
        cls.validate_params(params)
        if not isinstance(vtk_dataset, vtkCommonDataModel.vtkPolyData):
            raise check.CheckException(
                f"vtk of type {type(vtk_dataset)} is not of type vtkPolyData"
            )

        connectivity = vtkFiltersCore.vtkConnectivityFilter()
        connectivity.SetInputData(vtk_dataset)
        connectivity.SetExtractionModeToAllRegions()
        connectivity.Update()
        match connectivity.GetNumberOfExtractedRegions():
            case 0:
                # Case where there is no connection is an invalid input, not a failed check
                raise check.CheckException(
                    "No connected regions detected, this check cannot be run"
                )
            case 1:
                return check.CheckResult(check.CheckStatus.PASSED, None)
            case _:
                return check.CheckResult(
                    check.CheckStatus.FAILED, connectivity.GetOutput()
                )


@dataclass(frozen=True)
class FaceWindingConsistencyCheck(check.Check):
    """
    This does a consistency check of the face winding (face normals). Because there is no vtkFilter that can do this
    this is performed in pure Python at the moment, and can be slow if there are many elements.

    Suggest that it is skipped for large meshees -- the face winding can be seen by color in Paraview/Slicer by
    changing the backface color

    The current implementation uses filter vtkOrientPolyData, then compares the output to the input to see what has changed,
    if anything, using numpy + the connectivity arrays (relatively fast because this is compiled). If differences are found,
    python loop to construct evidence -- this is manageable for small amounts of problem elements.

    """

    definition = check.CheckDefinition(
        id="Face Winding Consistency Check",
        mesh_type=check.MeshType.SURFACE,
        param_types=None,
    )

    @classmethod
    def run(
        cls, vtk_dataset: vtkCommonDataModel.vtkDataSet, params: tuple[Any] | None
    ) -> check.CheckResult:
        cls.validate_params(params)
        if not isinstance(vtk_dataset, vtkCommonDataModel.vtkPolyData):
            raise check.CheckException(
                f"vtk of type {type(vtk_dataset)} is not of type vtkPolyData"
            )

        # use a OrientPolyData filter to "fix" the winding order
        orient = vtkFiltersCore.vtkOrientPolyData()
        orient.SetInputData(vtk_dataset)
        orient.ConsistencyOn()
        orient.AutoOrientNormalsOff()
        orient.NonManifoldTraversalOff()
        orient.FlipNormalsOff()
        orient.Update()

        # retrieve the connectivity arrays, use Numpy to figure out if they match
        original = vtk_to_numpy(vtk_dataset.GetPolys().GetConnectivityArray()).reshape(
            -1, 3
        )

        corrected = vtk_to_numpy(
            orient.GetOutput().GetPolys().GetConnectivityArray()
        ).reshape(-1, 3)

        flipped = np.any(original != corrected, axis=1)

        if flipped.any():
            # construct the evidence and return
            vtk_dataset.BuildLinks()

            neighbors = vtkCommonCore.vtkIdList()
            lines = vtkCommonDataModel.vtkCellArray()

            for cellId in np.where(flipped)[0].tolist():
                a, b, c = original[cellId].tolist()

                for start, end in ((a, b), (b, c), (c, a)):
                    vtk_dataset.GetCellEdgeNeighbors(cellId, start, end, neighbors)

                    # Ignore boundary and non-manifold edges.
                    if neighbors.GetNumberOfIds() != 1:
                        continue

                    # Both faces flipped: original winding was consistent,
                    # assuming the corrected mesh is consistently oriented.
                    if flipped[neighbors.GetId(0)]:
                        continue

                    lines.InsertNextCell(2)
                    lines.InsertCellPoint(start)
                    lines.InsertCellPoint(end)

            evidence_raw = vtkCommonDataModel.vtkPolyData()
            evidence_raw.SetPoints(vtk_dataset.GetPoints())
            evidence_raw.SetLines(lines)

            # return a copy so that the points are not shared
            evidence = vtkCommonDataModel.vtkPolyData()
            evidence.DeepCopy(evidence_raw)
            return check.CheckResult(check.CheckStatus.FAILED, evidence)

        else:
            return check.CheckResult(check.CheckStatus.PASSED, None)


@dataclass(frozen=True)
class DuplicateNodesCheck(check.Check):
    """
    This checks for nodes within a prescribed tolerance tolerance

    inputs
        tol : float
    """

    definition = check.CheckDefinition(
        id="Duplicate Nodes Check",
        mesh_type=check.MeshType.SURFACE,
        param_types=(float,),
    )

    @classmethod
    def run(
        cls, vtk_dataset: vtkCommonDataModel.vtkDataSet, params: tuple[Any] | None
    ) -> check.CheckResult:
        cls.validate_params(params)
        if not isinstance(vtk_dataset, vtkCommonDataModel.vtkPolyData):
            raise check.CheckException(
                f"vtk of type {type(vtk_dataset)} is not of type vtkPolyData"
            )

        tolerance: float = params[0]  # type: ignore

        locator = vtkCommonDataModel.vtkStaticPointLocator()
        locator.SetDataSet(vtk_dataset)
        locator.BuildLocator()

        num_points = vtk_dataset.GetNumberOfPoints()
        result = vtkCommonCore.vtkIdList()
        duplicate_ids = vtkCommonCore.vtkIdTypeArray()

        for i in range(num_points):
            pt = vtk_dataset.GetPoint(i)
            locator.FindPointsWithinRadius(tolerance, pt, result)

            if result.GetNumberOfIds() > 1:
                duplicate_ids.InsertNextValue(i)

        # if there are duplicate nodes, return them with a failed check. Otherwise return pass.
        if duplicate_ids.GetNumberOfTuples() > 0:
            # Create point selection
            selection_node = vtkCommonDataModel.vtkSelectionNode()
            selection_node.SetFieldType(vtkCommonDataModel.vtkSelectionNode.POINT)
            selection_node.SetContentType(vtkCommonDataModel.vtkSelectionNode.INDICES)
            selection_node.SetSelectionList(duplicate_ids)

            selection = vtkCommonDataModel.vtkSelection()
            selection.AddNode(selection_node)

            # Extract duplicate points
            extract = vtkExtractSelection()
            extract.SetInputData(0, vtk_dataset)
            extract.SetInputData(1, selection)
            extract.Update()

            return check.CheckResult(check.CheckStatus.FAILED, extract.GetOutput())
        else:
            return check.CheckResult(check.CheckStatus.PASSED, None)
