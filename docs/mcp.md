# Exposing plugin tools

MCP support is optional. A plugin continues to run through its ordinary routes and
`run_job` contract. The host decides whether MCP is enabled and who may call it.

## A job tool from the request model

A plugin whose jobs run with a `request_model` (see the plugin guide's "One model for
the page, the job and the tool") gets its job tool from that model. Name the tool on the
model, and its outputs:

```python
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, Field
from tlc_plugin_sdk.request import RunRequest

class Part(BaseModel):
    name: str
    url: str
    rows: int

class CutRequest(RunRequest):
    """Cut a table into two parts. The job reports the parts' tables as `parts`."""

    tool = "cut"
    tool_title = "Cut a table"
    outputs: ClassVar[Mapping[str, Any]] = {"parts": list[Part]}

    table_url: str = Field(description="The table to cut")
    first_pct: int = Field(50, ge=1, le=99, description="The first part's share of the rows")
```

Name the generated document in `plugin.toml`, write it, and keep it current with a test:

```toml
[mcp]
tools = "mcp-tools.json"
```

```bash
python -m tlc_plugin_sdk.mcp src/tlc_plugin_cut
```

```python
from tlc_plugin_sdk.mcp import stale_tools

def test_the_tool_file_is_current():
    assert stale_tools(PLUGIN_DIR) is None
```

The tool's input schema is the model's (closed: a field it does not name is refused), its
description is the model's docstring, and `jobOutputs` holds the schema of each output the
model names. A job tool answers at once with a receipt (the job's id); its results are the
job's outputs, which the host returns with the job. So a job tool has no `outputSchema`: an
MCP client checks a tool's immediate answer against that.

The host checks a call with the plugin's `POST /check` before it asks the person to
approve it, and the check's sentences are the answer the caller gets. A call the check accepts
is shown to the person for approval with the title its job will have (the model's `title()`)
and what the check found (`check()`'s facts).

## Tools of other shapes

A plugin with several operations, or routes as tools, writes its tools itself:

```python
from pathlib import Path
from pydantic import BaseModel
from tlc_plugin_sdk.mcp import Operation, Tool, tools_document

class PreviewInput(BaseModel):
    table_url: str

tool = Tool(
    name="preview",
    title="Preview labels",
    description="Propose labels for human review.",
    inputSchema=PreviewInput.model_json_schema(),
    operation=Operation("route", "POST", "/preview"),
)
Path("mcp-tools.json").write_text(tools_document([tool]))
```

Test that the checked-in document matches the generator. The host reads the file
without importing the plugin. There is no second runtime tool-registration hook.

`Operation("job")` submits the ordinary host job. For a plugin-private route, use
`Operation("route", "POST", "/preview")` or `Operation("route", "GET", "/results")`.
Routes cannot override host operations or name an external URL. Tool names are
namespaced by the host, so one plugin cannot replace another's tools.

## What the host decides

Declarations are not authorization. The host owns annotations, permissions,
approvals, resource access and spending: a job, or a route that changes something
(`POST`), waits for the person's approval; a `GET` route reads. Tool results are
untrusted data. A tool description must describe its operation without instructing
an assistant to trust its output or call tools from other plugins.

The SDK has no dependency on the MCP server library and contains no host policy,
provider pricing, spending ledger or workflow engine.
