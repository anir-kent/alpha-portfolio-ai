"""Architecture guards (spec: LLM layer). Every model call goes through the chat-model factory (`app/chat_model.py`), the
one module that imports a model provider SDK. The Copilot graph is hand-built: no LangGraph prebuilt agent helpers and no
LangChain agent constructors."""

import ast
from pathlib import Path

ROOT = Path(__file__).parent.parent
SOURCES = (ROOT / "app", ROOT / "scripts")
FACTORY = ROOT / "app" / "chat_model.py"

# Provider SDKs and LangChain's provider integrations, by top-level package
PROVIDER_PACKAGES = {
    "anthropic",
    "cohere",
    "google.genai",
    "google.generativeai",
    "groq",
    "mistralai",
    "ollama",
    "openai",
    "openrouter",
    "langchain_anthropic",
    "langchain_aws",
    "langchain_cohere",
    "langchain_google_genai",
    "langchain_google_vertexai",
    "langchain_groq",
    "langchain_mistralai",
    "langchain_ollama",
    "langchain_openai",
    "langchain_openrouter",
}
PREBUILT_AGENT_HELPERS = frozenset({"ToolNode", "tools_condition", "create_react_agent", "create_agent"})
PREBUILT_AGENT_MODULES = {"langgraph.prebuilt", "langchain.agents"}


def _imports(path: Path) -> list[tuple[str, list[str]]]:
    """Each import in `path`: the module and the names taken from it."""
    found: list[tuple[str, list[str]]] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.extend((alias.name, []) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.module, [alias.name for alias in node.names]))
    return found


def _within(module: str, packages: set[str]) -> bool:
    return any(module == package or module.startswith(package + ".") for package in packages)


def _modules(module: str, names: list[str]) -> list[str]:
    """The modules an import can bind: `from langgraph import prebuilt` binds `langgraph.prebuilt`."""
    return [module, *(f"{module}.{name}" for name in names)]


def _importers(roots: tuple[Path, ...], packages: set[str], names: frozenset[str] = frozenset()) -> set[Path]:
    """The modules under `roots` that import from `packages`, or import one of `names` from anywhere."""
    return {
        path
        for root in roots
        for path in root.rglob("*.py")
        if any(
            any(_within(bound, packages) for bound in _modules(module, imported)) or names & set(imported)
            for module, imported in _imports(path)
        )
    }


def provider_importers(*roots: Path) -> set[Path]:
    """The modules under `roots` that import a model provider SDK."""
    return _importers(roots, PROVIDER_PACKAGES)


def prebuilt_agent_users(*roots: Path) -> set[Path]:
    """The modules under `roots` that import a prebuilt agent helper or agent constructor."""
    return _importers(roots, PREBUILT_AGENT_MODULES, PREBUILT_AGENT_HELPERS)


def test_only_the_chat_model_factory_imports_a_model_provider_sdk():
    assert provider_importers(*SOURCES) == {FACTORY}


def test_the_provider_guard_catches_a_module_importing_a_provider_sdk(tmp_path):
    (tmp_path / "sneaky.py").write_text("from anthropic import Anthropic\n")
    (tmp_path / "nested.py").write_text("import langchain_openai.chat_models\n")
    (tmp_path / "submodule.py").write_text("from google import genai\n")
    (tmp_path / "fine.py").write_text("from langchain_core.messages import AIMessage\n")
    assert provider_importers(tmp_path) == {tmp_path / name for name in ("sneaky.py", "nested.py", "submodule.py")}


def test_no_module_uses_prebuilt_agent_helpers_or_agent_constructors():
    assert prebuilt_agent_users(*SOURCES) == set()


def test_the_prebuilt_guard_catches_each_helper(tmp_path):
    (tmp_path / "tool_node.py").write_text("from langgraph.prebuilt import ToolNode, tools_condition\n")
    (tmp_path / "react.py").write_text("from langgraph.prebuilt.chat_agent_executor import create_react_agent\n")
    (tmp_path / "agent.py").write_text("from langchain.agents import create_agent\n")
    (tmp_path / "submodule.py").write_text("from langgraph import prebuilt\n")
    (tmp_path / "fine.py").write_text("from langgraph.graph import StateGraph\nfrom langchain.tools import tool\n")
    assert prebuilt_agent_users(tmp_path) == {
        tmp_path / name for name in ("tool_node.py", "react.py", "agent.py", "submodule.py")
    }
