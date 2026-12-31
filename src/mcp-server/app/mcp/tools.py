"""
MCP Tools Implementation.

Example tools demonstrating MCP tool capabilities:
- get_weather: Get weather for a location
- calculate: Perform mathematical calculations
- get_current_time: Get current time
- echo: Echo back input
- generate_uuid: Generate a UUID
"""

import ast
import math
import operator
import random
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import structlog

from .models import Tool, ToolCallResponse, ToolContent, ToolInputSchema

logger = structlog.get_logger()


# ============================================================================
# Tool Registry
# ============================================================================


class ToolRegistry:
    """Registry of available MCP tools."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._handlers: dict[str, Callable[[dict[str, Any]], ToolCallResponse]] = {}
        self._register_builtin_tools()

    def _register_builtin_tools(self) -> None:
        """Register all built-in tools."""
        self.register(
            Tool(
                name="get_weather",
                description="Get the current weather for a location",
                inputSchema=ToolInputSchema(
                    type="object",
                    properties={
                        "location": {
                            "type": "string",
                            "description": "City name or zip code",
                        },
                        "units": {
                            "type": "string",
                            "description": "Temperature units (celsius or fahrenheit)",
                            "enum": ["celsius", "fahrenheit"],
                        },
                    },
                    required=["location"],
                ),
            ),
            get_weather,
        )

        self.register(
            Tool(
                name="calculate",
                description="Perform a mathematical calculation",
                inputSchema=ToolInputSchema(
                    type="object",
                    properties={
                        "expression": {
                            "type": "string",
                            "description": (
                                "Mathematical expression to evaluate (e.g., '2 + 2', 'sqrt(16)')"
                            ),
                        }
                    },
                    required=["expression"],
                ),
            ),
            calculate,
        )

        self.register(
            Tool(
                name="get_current_time",
                description="Get the current date and time",
                inputSchema=ToolInputSchema(
                    type="object",
                    properties={
                        "timezone": {
                            "type": "string",
                            "description": "Timezone name (e.g., 'UTC', 'America/New_York')",
                        },
                        "format": {
                            "type": "string",
                            "description": "Output format ('iso', 'unix', or 'human')",
                            "enum": ["iso", "unix", "human"],
                        },
                    },
                    required=[],
                ),
            ),
            get_current_time,
        )

        self.register(
            Tool(
                name="echo",
                description="Echo back the provided message",
                inputSchema=ToolInputSchema(
                    type="object",
                    properties={
                        "message": {
                            "type": "string",
                            "description": "Message to echo back",
                        },
                        "repeat": {
                            "type": "integer",
                            "description": "Number of times to repeat (1-10)",
                            "minimum": 1,
                            "maximum": 10,
                        },
                    },
                    required=["message"],
                ),
            ),
            echo,
        )

        self.register(
            Tool(
                name="generate_uuid",
                description="Generate a new UUID (Universally Unique Identifier)",
                inputSchema=ToolInputSchema(
                    type="object",
                    properties={
                        "version": {
                            "type": "integer",
                            "description": "UUID version (1 or 4)",
                            "enum": [1, 4],
                        }
                    },
                    required=[],
                ),
            ),
            generate_uuid_tool,
        )

        self.register(
            Tool(
                name="random_number",
                description="Generate a random number",
                inputSchema=ToolInputSchema(
                    type="object",
                    properties={
                        "min": {
                            "type": "number",
                            "description": "Minimum value (inclusive)",
                        },
                        "max": {
                            "type": "number",
                            "description": "Maximum value (inclusive)",
                        },
                        "integer": {
                            "type": "boolean",
                            "description": "Return an integer (true) or float (false)",
                        },
                    },
                    required=["min", "max"],
                ),
            ),
            random_number,
        )

    def register(self, tool: Tool, handler: Callable[[dict[str, Any]], ToolCallResponse]) -> None:
        """Register a tool with its handler."""
        self._tools[tool.name] = tool
        self._handlers[tool.name] = handler
        logger.info("tool_registered", tool_name=tool.name)

    def list_tools(self) -> list[Tool]:
        """Get list of all available tools."""
        return list(self._tools.values())

    def get_tool(self, name: str) -> Tool:
        """Get a specific tool by name."""
        if name not in self._tools:
            raise ValueError(f"Tool not found: {name}")
        return self._tools[name]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolCallResponse:
        """Call a tool with the given arguments."""
        if name not in self._handlers:
            return ToolCallResponse(
                content=[
                    ToolContent(
                        type="text",
                        text=f"Error: Tool '{name}' not found",
                    )
                ],
                isError=True,
            )

        try:
            logger.info("tool_call_starting", tool_name=name, arguments=arguments)
            result = self._handlers[name](arguments)
            logger.info("tool_call_completed", tool_name=name)
            return result
        except Exception as e:
            logger.error("tool_call_failed", tool_name=name, error=str(e), exc_info=True)
            return ToolCallResponse(
                content=[
                    ToolContent(
                        type="text",
                        text=f"Error executing tool '{name}': {e!s}",
                    )
                ],
                isError=True,
            )


# ============================================================================
# Tool Handlers
# ============================================================================


def get_weather(arguments: dict[str, Any]) -> ToolCallResponse:
    """
    Get weather for a location (fake implementation).

    Returns simulated weather data.
    """
    location = arguments.get("location", "Unknown")
    units = arguments.get("units", "fahrenheit")

    # Simulate weather data
    conditions = ["Sunny", "Partly Cloudy", "Cloudy", "Rainy", "Snowy"]
    condition = random.choice(conditions)

    if units == "celsius":
        temp = random.randint(-10, 35)
        unit_symbol = "°C"
    else:
        temp = random.randint(14, 95)
        unit_symbol = "°F"

    humidity = random.randint(30, 90)
    wind_speed = random.randint(0, 30)

    weather_text = f"""Weather for {location}:
Temperature: {temp}{unit_symbol}
Condition: {condition}
Humidity: {humidity}%
Wind Speed: {wind_speed} mph

Note: This is simulated weather data for demonstration purposes."""

    return ToolCallResponse(
        content=[
            ToolContent(
                type="text",
                text=weather_text,
            )
        ],
        isError=False,
    )


# --- Arithmetic evaluator for the calculate tool ---------------------------
#
# The expression comes straight from the MCP client, so it is never passed to
# eval(): emptying __builtins__ does not sandbox eval, because attribute access
# (().__class__.__base__.__subclasses__()) still reaches arbitrary objects.
# Instead the expression is parsed and only the node types below are
# evaluated; anything else (attributes, subscripts, names outside the tables,
# keyword arguments, comprehensions, lambdas) is rejected.

_MAX_EXPRESSION_LENGTH = 200
# Bound ** and pow() so a short expression cannot allocate a huge integer.
_MAX_POWER_BASE = 1_000_000
_MAX_POWER_EXPONENT = 100
# Bound list repetition ([0] * n) so a short expression cannot build a huge list.
_MAX_REPEATED_ELEMENTS = 1_000


def _bounded_pow(base: Any, exponent: Any, *modulus: Any) -> Any:
    """pow() that refuses operands large enough to exhaust CPU or memory."""
    if abs(exponent) > _MAX_POWER_EXPONENT or abs(base) > _MAX_POWER_BASE:
        raise ValueError("power operands are too large")
    return pow(base, exponent, *modulus)


def _count_elements(value: Any) -> int:
    """Count the elements of a list at every depth, nested lists included."""
    if not isinstance(value, list):
        return 0
    return sum(1 + _count_elements(element) for element in value)


def _bounded_mul(left: Any, right: Any) -> Any:
    """Multiply, refusing list repetition large enough to exhaust CPU or memory."""
    for operand, count in ((left, right), (right, left)):
        if (
            isinstance(operand, list)
            and isinstance(count, int)
            and _count_elements(operand) * count > _MAX_REPEATED_ELEMENTS
        ):
            raise ValueError("repeated list is too large")
    return operator.mul(left, right)


_BINARY_OPERATORS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: _bounded_mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: _bounded_pow,
}

_UNARY_OPERATORS: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _bounded_round(number: Any, ndigits: Any = None) -> Any:
    """round() that never builds a power of ten far larger than its operand.

    For an int and a negative ndigits, round() computes 10 ** -ndigits exactly,
    so round(1, -999999999) would hang the server. An int of b bits is less than
    half of 10 ** n for every n > b, so the rounded value is then always 0.
    """
    if isinstance(number, int) and isinstance(ndigits, int) and -ndigits > number.bit_length():
        return 0
    return round(number, ndigits)


_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "round": _bounded_round,
    "min": min,
    "max": max,
    "sum": sum,
    "pow": _bounded_pow,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
}

_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
}


def _evaluate_node(node: ast.AST) -> Any:
    """Evaluate one node of a parsed arithmetic expression."""
    if isinstance(node, ast.Constant):
        # bool is an int subclass; exclude it along with str, bytes, complex.
        if isinstance(node.value, bool) or not isinstance(node.value, int | float):
            raise ValueError("only numbers are allowed")
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in _CONSTANTS:
            raise ValueError(f"unknown name: {node.id}")
        return _CONSTANTS[node.id]
    if isinstance(node, ast.BinOp):
        binary = _BINARY_OPERATORS.get(type(node.op))
        if binary is None:
            raise ValueError("operator not allowed")
        return binary(_evaluate_node(node.left), _evaluate_node(node.right))
    if isinstance(node, ast.UnaryOp):
        unary = _UNARY_OPERATORS.get(type(node.op))
        if unary is None:
            raise ValueError("operator not allowed")
        return unary(_evaluate_node(node.operand))
    if isinstance(node, ast.List | ast.Tuple):
        return [_evaluate_node(element) for element in node.elts]
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise ValueError("function not allowed")
        if node.keywords:
            raise ValueError("keyword arguments are not allowed")
        return _FUNCTIONS[node.func.id](*(_evaluate_node(arg) for arg in node.args))
    raise ValueError("expression not allowed")


def _evaluate_expression(expression: str) -> Any:
    """Evaluate an arithmetic expression without using eval()."""
    if len(expression) > _MAX_EXPRESSION_LENGTH:
        raise ValueError(f"expression is longer than {_MAX_EXPRESSION_LENGTH} characters")
    tree = ast.parse(expression.strip(), mode="eval")
    return _evaluate_node(tree.body)


def calculate(arguments: dict[str, Any]) -> ToolCallResponse:
    """
    Perform a mathematical calculation.

    Supports basic arithmetic and common math functions.
    """
    expression = arguments.get("expression", "")

    if not expression:
        return ToolCallResponse(
            content=[ToolContent(type="text", text="Error: No expression provided")],
            isError=True,
        )

    try:
        result = _evaluate_expression(expression)

        return ToolCallResponse(
            content=[
                ToolContent(
                    type="text",
                    text=f"Result: {result}\n\nExpression: {expression}",
                )
            ],
            isError=False,
        )

    except Exception as e:
        return ToolCallResponse(
            content=[
                ToolContent(
                    type="text",
                    text=f"Error evaluating expression: {e!s}",
                )
            ],
            isError=True,
        )


def get_current_time(arguments: dict[str, Any]) -> ToolCallResponse:
    """Get the current date and time."""
    format_type = arguments.get("format", "iso")
    timezone = arguments.get("timezone", "UTC")

    # Naive UTC, as utcnow() returned, so the formats below stay the same.
    now = datetime.now(UTC).replace(tzinfo=None)

    if format_type == "unix":
        result = f"Unix timestamp: {int(now.timestamp())}"
    elif format_type == "human":
        result = f"Current time: {now.strftime('%A, %B %d, %Y at %I:%M:%S %p')} {timezone}"
    else:  # iso
        result = f"ISO 8601: {now.isoformat()}Z (timezone: {timezone})"

    return ToolCallResponse(
        content=[ToolContent(type="text", text=result)],
        isError=False,
    )


def echo(arguments: dict[str, Any]) -> ToolCallResponse:
    """Echo back the provided message."""
    message = arguments.get("message", "")
    repeat = arguments.get("repeat", 1)

    # Validate repeat count
    if not isinstance(repeat, int) or repeat < 1 or repeat > 10:
        repeat = 1

    result = "\n".join([message] * repeat)

    return ToolCallResponse(
        content=[ToolContent(type="text", text=result)],
        isError=False,
    )


def generate_uuid_tool(arguments: dict[str, Any]) -> ToolCallResponse:
    """Generate a new UUID."""
    version = arguments.get("version", 4)

    if version == 1:
        # A random node instead of the default, which is this host's MAC address.
        # RFC 9562 sets the multicast bit (1 << 40) to mark it as random.
        new_uuid = uuid.uuid1(node=secrets.randbits(48) | (1 << 40))
        uuid_type = "UUID v1 (time-based)"
    else:
        new_uuid = uuid.uuid4()
        uuid_type = "UUID v4 (random)"

    result = f"{uuid_type}: {new_uuid!s}"

    return ToolCallResponse(
        content=[ToolContent(type="text", text=result)],
        isError=False,
    )


def random_number(arguments: dict[str, Any]) -> ToolCallResponse:
    """Generate a random number."""
    min_val = arguments.get("min", 0)
    max_val = arguments.get("max", 100)
    is_integer = arguments.get("integer", True)

    if min_val > max_val:
        return ToolCallResponse(
            content=[
                ToolContent(
                    type="text",
                    text="Error: min value cannot be greater than max value",
                )
            ],
            isError=True,
        )

    number: float
    if is_integer:
        number = random.randint(int(min_val), int(max_val))
    else:
        number = random.uniform(min_val, max_val)

    result = f"Random number between {min_val} and {max_val}: {number}"

    return ToolCallResponse(
        content=[ToolContent(type="text", text=result)],
        isError=False,
    )


# ============================================================================
# Global Tool Registry Instance
# ============================================================================

tool_registry = ToolRegistry()
