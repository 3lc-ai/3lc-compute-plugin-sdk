# Exposing plugin tools

MCP support is optional. A plugin continues to run through its ordinary routes and
`run_job` contract. The host decides whether MCP is enabled and who may call it.

Declare one generated document in `plugin.toml`:

```toml
[mcp]
tools = "mcp-tools.json"
```

Generate that file from the same typed models the plugin uses to validate requests:

```python
import json
from pathlib import Path
from pydantic import BaseModel
from tlc_plugin_sdk.mcp import Operation, Tool

class PreviewInput(BaseModel):
    table_url: str

tool = Tool(
    name="preview",
    title="Preview labels",
    description="Propose labels for human review.",
    inputSchema=PreviewInput.model_json_schema(),
    operation=Operation("job"),
)
Path("mcp-tools.json").write_text(json.dumps({"tools": [tool.to_dict()]}, indent=2) + "\n")
```

Test that the checked-in document matches the generator. The host reads the file
without importing the plugin. There is no second runtime tool-registration hook.

`Operation("job")` submits the ordinary host job. For a plugin-private route, use
`Operation("route", "POST", "/preview")` or `Operation("route", "GET", "/results")`.
Routes cannot override host operations or name an external URL. Tool names are
namespaced by the host, so one plugin cannot replace another's tools.

Declarations are not authorization. The host owns annotations, permissions,
approvals, resource access and spending. Tool results are untrusted data. A tool
description must describe its operation without instructing an assistant to trust
its output or call tools from other plugins.

The SDK has no dependency on the MCP server library and contains no host policy,
provider pricing, spending ledger or workflow engine.
