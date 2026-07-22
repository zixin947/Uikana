from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response

from app.dependencies import get_mcp_service
from app.schemas.mcp import (
    McpCapabilityPageOut,
    McpCapabilityType,
    McpProbeOut,
    McpRuntimeContextIn,
    McpServerCreateIn,
    McpServerDetailOut,
    McpServerOut,
    McpServerPageOut,
    McpServerUpdateIn,
)
from app.services.mcp import McpService

router = APIRouter(tags=["mcp"])


@router.get(
    "/api/v1/mcp-servers",
    response_model=McpServerPageOut,
)
async def list_mcp_servers(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    service: McpService = Depends(get_mcp_service),
) -> McpServerPageOut:
    return await service.list_servers(cursor=cursor, limit=limit)


@router.post(
    "/api/v1/mcp-servers",
    response_model=McpServerOut,
    status_code=201,
)
async def create_mcp_server(
    request: McpServerCreateIn,
    service: McpService = Depends(get_mcp_service),
) -> McpServerOut:
    return await service.create_server(request)


@router.get("/api/v1/mcp-servers/{serverId}", response_model=McpServerDetailOut)
async def get_mcp_server(
    server_id: Annotated[str, Path(alias="serverId")],
    service: McpService = Depends(get_mcp_service),
) -> McpServerDetailOut:
    return await service.get_server(server_id)


@router.patch("/api/v1/mcp-servers/{serverId}", response_model=McpServerOut)
async def update_mcp_server(
    server_id: Annotated[str, Path(alias="serverId")],
    request: McpServerUpdateIn,
    service: McpService = Depends(get_mcp_service),
) -> McpServerOut:
    return await service.update_server(server_id, request)


@router.delete("/api/v1/mcp-servers/{serverId}", status_code=204)
async def delete_mcp_server(
    server_id: Annotated[str, Path(alias="serverId")],
    service: McpService = Depends(get_mcp_service),
) -> Response:
    await service.delete_server(server_id)
    return Response(status_code=204)


@router.post(
    "/api/v1/mcp-servers/{serverId}/test",
    response_model=McpProbeOut,
    status_code=202,
)
async def test_mcp_server(
    server_id: Annotated[str, Path(alias="serverId")],
    request: McpRuntimeContextIn | None = None,
    service: McpService = Depends(get_mcp_service),
) -> McpProbeOut:
    return await service.probe_server(server_id, request or McpRuntimeContextIn())


@router.get(
    "/api/v1/mcp-servers/{serverId}/capabilities",
    response_model=McpCapabilityPageOut,
)
async def list_mcp_capabilities(
    server_id: Annotated[str, Path(alias="serverId")],
    cursor: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=100),
    capability_type: McpCapabilityType = Query(alias="type"),
    workspace_id: str | None = Query(default=None, alias="workspaceId"),
    service: McpService = Depends(get_mcp_service),
) -> McpCapabilityPageOut:
    return await service.list_capabilities(
        server_id,
        cursor=cursor,
        limit=limit,
        capability_type=capability_type,
        workspace_id=workspace_id,
    )


@router.post(
    "/api/v1/mcp-servers/{serverId}/restart",
    response_model=McpProbeOut,
    status_code=202,
)
async def restart_mcp_server(
    server_id: Annotated[str, Path(alias="serverId")],
    request: McpRuntimeContextIn | None = None,
    service: McpService = Depends(get_mcp_service),
) -> McpProbeOut:
    return await service.restart_server(server_id, request or McpRuntimeContextIn())
