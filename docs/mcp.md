# Exposing plugin tools

MCP support is optional. A plugin continues to run through its ordinary routes and
`run_job` contract. The host decides whether MCP is enabled and who may call it. A plugin
offers its jobs and routes as tools, and the lists its routes answer as lists the Assistant
queries ([Lists](#lists)).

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

The host itself checks only the call's argument names and the keys it owns; the values are the
check's, read by the model as the job reads them, so a number a model writes as text (`"2"`) is a
number. Write each field's type as the job reads it, and don't widen its schema to take text. A
plugin that doesn't check requests has its call's values checked against the schema instead.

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
without importing the plugin. There is no runtime registration of job or route tools; a page's own
commands are page tools (below).

A job tool written by hand for a plugin with a request model is checked by the whole model: the
host leaves its values to the plugin's check, so a bound that only the tool's schema sets is never
applied. Keep such a schema no narrower than the model.

`Operation("job")` submits the ordinary host job. For a plugin-private route, use
`Operation("route", "POST", "/preview")` or `Operation("route", "GET", "/results")`.
Routes cannot override host operations or name an external URL. Tool names are
namespaced by the host, so one plugin cannot replace another's tools.

## Lists

A list the plugin's routes answer (the models it trains, the runs it has made) is one the Assistant queries with
`hub.query` and `hub.describe`, as it queries the Hub's own lists. The host answers each query: it reads the route,
then filters, sorts, pages and describes the records, with the meaning every list has. So the route answers the
records, all of them for the scope it is asked for; it never filters or pages for a query.

Declare the lists on the plugin class:

```python
from tlc_plugin_sdk import ComputePlugin
from tlc_plugin_sdk.mcp import ListColumn, Operation, PluginList

class ZooPlugin(ComputePlugin):
    lists = (
        PluginList(
            name="models",
            title="Models",
            description="The models this plugin trains. model_name takes a name from here.",
            identity="name",
            default_columns=("name", "family", "image_size"),
            columns=(
                ListColumn("name", "Name", "string", "The model's name, as model_name takes it."),
                ListColumn("family", "Family", "category", values=("ConvNeXt", "ResNet", "ViT")),
                ListColumn("image_size", "Image size", "int", "The side of the input image, in pixels."),
                ListColumn("datasets", "Pretrained on", "category", several=True),
                ListColumn(
                    "source", "Source", "category", "Where the models come from.",
                    values=("hub", "local"), scope=True, default="hub",
                ),
            ),
            route=Operation("route", "GET", "/models", query=("source",)),
        ),
    )
```

Name the generated document in `plugin.toml`, write it, and keep it current with a test:

```toml
[mcp]
lists = "mcp-lists.json"
```

```bash
python -m tlc_plugin_sdk.mcp src/tlc_plugin_zoo
```

```python
from tlc_plugin_sdk.mcp import stale_lists

def test_the_lists_file_is_current():
    assert stale_lists(PLUGIN_DIR) is None
```

The generator writes each document the manifest names: the job tool from the request model, the lists from
`lists`. A plugin without a request model writes its tools document itself, and the generator leaves it as it is.
The lists have a document of their own so that a host that reads only tools keeps the plugin's tools; a host that
doesn't read lists ignores the key. The host names a list `<plugin id>.<name>` and reads its document without
importing the plugin.

A declaration that breaks a rule raises `ValueError`, naming the list, the column and the rule, when the plugin's
module is imported: in the plugin's own test, and in every worker that runs it. A plugin declares at most 16 lists, a
list at most 32 columns, and a category at most 32 values (`MAX_LISTS`, `MAX_LIST_COLUMNS`, `MAX_CATEGORY_VALUES`
and the other bounds in `tlc_plugin_sdk.mcp`).

### Columns

| Type | Holds | A record's value |
|---|---|---|
| `string` | text, matched by value or by word | a string |
| `category` | one of a few values; `values` declares them when they are known | a string |
| `int`, `float` | a number | a number |
| `money` | an amount in the currency its `currency` column names | a number |
| `bool` | yes or no | `true` or `false` |
| `date` | a time | seconds or milliseconds since the epoch, or ISO text (`2026-12-01`, `2026-12-01T09:00Z`) |

A `string` or `category` column with `several=True` holds a list of values, and a condition holds when any of them
passes. A value left out, or `null`, is empty. The identity tells records apart within one scope.

Describe each column as a person reads it, with its unit. A value too costly to work out for every record (one that
needs a model built) is no column: it stays a route tool, or what the check finds.

### Scope

A list over a part of something (one folder, one run) has scope columns. Each is a query field of the route: a query
names one value of it, which the host asks the route for, instead of filtering the records by it. `default` is the
value the host asks for when a query names none; without one, the field is left out and the route takes its own,
which the column's description says. A scope column is one `string`, or a `category` that declares its values. The
route's path takes no `{identifier}`, since a query may leave its scope out.

### What the route answers

With status 200, one of:

- the records: a JSON array of objects, each with the declared columns as its keys. A route a page already reads as
  such an array serves as it is.
- `{"items": [...], "partial": "sentence"}` when it answered short: a window of what matched (the first 100 of a
  search), and why.
- `{"status": "not_ready", "message": "sentence"}` while it prepares (a registry it is still reading, an analysis
  still computing). The Assistant asks again.
- `{"status": "not_applied", "message": "sentence"}` when it refuses the scope it was asked for: none named where one
  is needed, or one it doesn't know. The sentence says what to name instead.

Any other status is the route failing, which the Assistant hears as the list being unavailable. The route reads with
the caller's own access, as any of the plugin's routes does.

### What never goes in a column

A list's records reach the Assistant, and the model behind it. Declare no column for a credential, a signed or
stream URL, or a link's key, and answer nothing in a record that the person asking shouldn't read.

## Page tools

A job tool runs without the page. Some commands belong to an open page instead: what a person
does there, on what the page shows (show these runs on the chart, snapshot this box). The page
offers them itself, while it is open:

```js
const API = window.PLUGIN_API;
API.tools.handle('make_box', {
  title: 'Make a box',
  description: 'Draw a box of a color. Answers its box_id.',
  inputSchema: {type: 'object', properties: {color: {enum: ['red', 'blue']}}, required: ['color'],
    additionalProperties: false},
  timeoutMs: 5000,
}, (args, call) => ({box_id: drawBox(args.color)}));
```

The Hub lists a page's tools with the page (`hub.list_views`) and runs one when the Assistant asks
(`hub.call_view`), in the person's tab, with the arguments checked against `inputSchema` first.
The answer is a JSON object; a thrown error answers `{status: 'not_applied', message}`.
`call.current()` turns false at the deadline (`timeoutMs`, at most 60 s): a longer command is a
job. Ids a tool hands out (`box_id`) live as long as the page. `handle()` returns a function that
withdraws the tool.

Offer a page's tools as its scripts run: the runtime tells the Hub once they have run, and a page
the Assistant has just opened (`hub.open`) is reported with the tools it offered by then. A tool
offered later shows in the next `hub.list_views`. A page the Hub keeps hidden while the person is
elsewhere still runs its tools, and still paints.

An answer may carry pictures for the Assistant to look at: `images: [{mime_type, data}]`, base64
PNG, JPEG or WebP, at most four of 1.5 MiB each; the host checks their bytes and refuses the whole
answer otherwise. "Save an image" means a file for the person: the page downloads it and answers
`{saved: name}`, and pixels go to the model only when it must look.

A page tool is never a way into the page's widgets: it is a command with typed inputs and an
answer, as a job is. It is not in `mcp-tools.json` and Compute never sees it: only the person's
tab, while its Assistant panel is open, reaches it.

## What the host decides

Declarations are not authorization. The host owns annotations, permissions,
approvals, resource access and spending: a job, or a route that changes something
(`POST`), waits for the person's approval; a `GET` route, and a list, reads. Tool results are
untrusted data. A tool description must describe its operation without instructing
an assistant to trust its output or call tools from other plugins.

The SDK has no dependency on the MCP server library and contains no host policy,
provider pricing, spending ledger or workflow engine.
