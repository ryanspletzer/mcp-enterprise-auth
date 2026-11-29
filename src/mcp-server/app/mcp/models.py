"""
MCP Protocol Models and Schemas.

Defines the data structures for the Model Context Protocol including:
- Initialize request/response
- Tools (list, call)
- Resources (list, read)
- Prompts (list, get)
- Notifications

Following the MCP specification.
"""

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

# ============================================================================
# MCP Protocol Version
# ============================================================================

MCP_PROTOCOL_VERSION = "2024-11-05"


# ============================================================================
# Common Types
# ============================================================================


class ToolInputSchema(BaseModel):
    """JSON Schema for tool input parameters."""

    type: str = "object"
    properties: dict[str, Any] = Field(default_factory=dict)
    required: list[str] = Field(default_factory=list)
    additionalProperties: bool = False


class Implementation(BaseModel):
    """Implementation details for client or server."""

    name: str
    version: str


# ============================================================================
# Initialize Request/Response
# ============================================================================


class ClientCapabilities(BaseModel):
    """Capabilities advertised by the client."""

    roots: dict[str, bool] | None = None
    sampling: dict[str, bool] | None = None
    experimental: dict[str, Any] | None = None


class InitializeRequest(BaseModel):
    """Initialize request from client."""

    protocolVersion: str
    capabilities: ClientCapabilities
    clientInfo: Implementation


class ServerCapabilities(BaseModel):
    """Capabilities advertised by the server."""

    tools: dict[str, bool] | None = Field(default_factory=lambda: {"listChanged": True})
    resources: dict[str, bool] | None = Field(default_factory=lambda: {"listChanged": True})
    prompts: dict[str, bool] | None = Field(default_factory=lambda: {"listChanged": True})
    logging: dict[str, bool] | None = None
    experimental: dict[str, Any] | None = None


class InitializeResponse(BaseModel):
    """Initialize response from server."""

    protocolVersion: str
    capabilities: ServerCapabilities
    serverInfo: Implementation
    instructions: str | None = None


# ============================================================================
# Tools
# ============================================================================


class Tool(BaseModel):
    """Tool definition."""

    name: str
    description: str
    inputSchema: ToolInputSchema


class ToolsListRequest(BaseModel):
    """Request to list available tools."""

    cursor: str | None = None


class ToolsListResponse(BaseModel):
    """Response with list of tools."""

    tools: list[Tool]
    nextCursor: str | None = None


class ToolCallRequest(BaseModel):
    """Request to call a tool."""

    name: str
    arguments: dict[str, Any] | None = Field(default_factory=dict)


class ToolContent(BaseModel):
    """Content returned by a tool."""

    type: str  # "text", "image", "resource"
    text: str | None = None
    data: str | None = None  # Base64 encoded for images
    mimeType: str | None = None
    uri: str | None = None  # For resource references


class ToolCallResponse(BaseModel):
    """Response from calling a tool."""

    content: list[ToolContent]
    isError: bool = False


# ============================================================================
# Resources
# ============================================================================


class Resource(BaseModel):
    """Resource definition."""

    uri: str
    name: str
    description: str | None = None
    mimeType: str | None = None


class ResourcesListRequest(BaseModel):
    """Request to list available resources."""

    cursor: str | None = None


class ResourcesListResponse(BaseModel):
    """Response with list of resources."""

    resources: list[Resource]
    nextCursor: str | None = None


class ResourceReadRequest(BaseModel):
    """Request to read a resource."""

    uri: str


class ResourceContent(BaseModel):
    """Content of a resource."""

    uri: str
    mimeType: str | None = None
    text: str | None = None
    blob: str | None = None  # Base64 encoded binary data


class ResourceReadResponse(BaseModel):
    """Response with resource contents."""

    contents: list[ResourceContent]


# ============================================================================
# Prompts
# ============================================================================


class PromptArgument(BaseModel):
    """Prompt argument definition."""

    name: str
    description: str | None = None
    required: bool = False


class Prompt(BaseModel):
    """Prompt definition."""

    name: str
    description: str | None = None
    arguments: list[PromptArgument] = Field(default_factory=list)


class PromptsListRequest(BaseModel):
    """Request to list available prompts."""

    cursor: str | None = None


class PromptsListResponse(BaseModel):
    """Response with list of prompts."""

    prompts: list[Prompt]
    nextCursor: str | None = None


class PromptGetRequest(BaseModel):
    """Request to get a prompt."""

    name: str
    arguments: dict[str, str] | None = Field(default_factory=dict)


class PromptMessage(BaseModel):
    """Message in a prompt."""

    role: str  # "user" or "assistant"
    content: dict[str, Any]  # Text or image content


class PromptGetResponse(BaseModel):
    """Response with prompt messages."""

    description: str | None = None
    messages: list[PromptMessage]


# ============================================================================
# Notifications
# ============================================================================


class NotificationType(str, Enum):
    """Types of notifications."""

    TOOLS_LIST_CHANGED = "notifications/tools/list_changed"
    RESOURCES_LIST_CHANGED = "notifications/resources/list_changed"
    PROMPTS_LIST_CHANGED = "notifications/prompts/list_changed"
    PROGRESS = "notifications/progress"
    MESSAGE = "notifications/message"


class ProgressNotification(BaseModel):
    """Progress notification."""

    progressToken: str
    progress: float  # 0.0 to 1.0
    total: float | None = None


class MessageNotification(BaseModel):
    """Message notification."""

    level: str  # "debug", "info", "warning", "error"
    logger: str | None = None
    data: Any


class LoggingLevel(str, Enum):
    """Logging levels."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


# ============================================================================
# Error Response
# ============================================================================


class MCPError(BaseModel):
    """MCP error response."""

    code: int
    message: str
    data: Any | None = None


# ============================================================================
# Request/Response Envelope (JSON-RPC style)
# ============================================================================


class MCPRequest(BaseModel):
    """MCP request envelope."""

    jsonrpc: str = "2.0"
    id: str | int | None = None
    method: str
    params: dict[str, Any] | None = None


class MCPResponse(BaseModel):
    """MCP response envelope."""

    jsonrpc: str = "2.0"
    id: str | int | None = None
    result: Any | None = None
    error: MCPError | None = None


class MCPNotification(BaseModel):
    """MCP notification (no response expected)."""

    jsonrpc: str = "2.0"
    method: str
    params: dict[str, Any] | None = None
