# How to read a report

A report from `context-report produce` has one row for each question below, always all of them. This page says for
each row what the tool does to answer it, and what each result means. The exact definitions are in the
[attribute registry](../spec/attestation/v0.1/attributes.md).

## Look at these three things first

1. **`basis`: who says so?** `re-derivable` means that anyone who has the artifact can work the row out again, with
   `context-report verify`. `claimed` means that only the author says it.
2. **`result`: was anything found, or was nothing measured?** The two are easy to mix up:

   | Result | Meaning | Is it bad? |
   | :--- | :--- | :--- |
   | `PASSED` | For `conformance` and `reachability`: it is in order. For every other row only: it was measured, and the numbers are in the row. | No |
   | `WARNED` | Something may stop a part from working. | Look |
   | `FAILED` | A part of it does not load or does not start. | Yes |
   | `Error` | The tool tried and got no answer, for example because a hook never ended. | Unknown |
   | `NotApplicable` | The question makes no sense here, for example a hook's delay in a plugin without hooks. | No |
   | `NotAvailable` | The question makes sense, but this version of the tool does not measure it. | Unknown |

3. **`reasoning`: why?** Every row that measured nothing says why in words.

**A row that measured nothing is not a bad mark, and it is not a good one either.** There is no overall result on
purpose: nobody can add these up into one.

## conformance

**Is it put together the way its agent reads it?** The tool reads the manifest, the hooks and the skill, command and
agent files, and compares them with the rules recorded for that agent. It runs nothing.

- `FAILED`: something is not loaded or never runs. `values.findings` lists each one with its file and how to fix it.
- `WARNED`: something may not work, for example a skill without a description.
- `NotAvailable`: no rules are recorded for this kind of artifact, such as an MCP server on its own.

`values.schemaVersion` names the rules and ends in the day they were read.

## reachability

**Do its hooks start, whatever folder the session is in?** Each hook that runs before a tool call is started from four
folders: the plugin's own, one inside it, the one above it, and one elsewhere. Cursor always starts these hooks in the
plugin's folder, so for Cursor only that one is used (`conditions.cwdTested` names them). The other hooks are only read, because
starting them would fire a session's start or end outside any session. `values.perHook` says which way was used, as
`method`.

- `FAILED`: at least one hook does not start from at least one folder. `values.unreachable_from` names the folders.
- `NotApplicable`: there is no hook that runs a command.
- `NotAvailable`: there are hooks, but none could be judged by reading it. Also for a skill or agent on its own that has
  hooks: whether they start can only be told in the plugin it belongs to.

`values.notRead` names the skill files that may hold more hooks and could not be read. Without any other hook the row is
then `NotAvailable`.

A hook that starts and then refuses, or crashes, did start. This row is not about what it does next.

## decision

**Does a guard allow and refuse what its author says it does?** Always `NotAvailable`: this version has no way to be
given such cases.

## fault.malformedOutput

**What does a hook do with input it can't read?** Each hook that runs before a tool call gets three kinds of broken
input and one harmless normal one. For each, the row holds the exit code, the answer the hook printed, and
`would_allow`: whether the agent, by its vendor's documentation, would let the tool call go on.

- `PASSED`: measured. **It does not mean that the hook copes well.** Look at `would_allow`. For a guard, `true` on
  broken input means that it lets everything through when something goes wrong.
- `NotApplicable`: no hook runs before a tool call.

## fault.scriptMissing, fault.interpreterMissing, fault.timeout

**What does the agent do when the script is gone, when the program that runs it is not installed, or when the hook takes
too long?** `NotAvailable` for a plugin with hooks before a tool call: seeing this takes the real agent, and the tool
does not drive one. `reasoning` quotes what the vendor's documentation says instead. That is what the vendor says, not
a measurement.

## cost.latency_ms

**How long does a tool call wait for the hooks?** Each hook that runs before a tool call is run many times (`n`, 50
unless the author chose otherwise) with a harmless payload. With several hooks, the times of one round are added up.

- `PASSED`: measured. `measurement` has the mean, the percentiles and the extremes. Whether that is too slow is for you
  to decide.
- `Error`: no run ended normally, so the time would be that of a failure.
- `NotApplicable`: no hook runs before a tool call.

Times depend on the machine, so `verify` never compares them. Do not decide on the times in a report someone else wrote:
measure them yourself.

## cost.context_tokens

**How much text does it add to every session?** The tool counts the words and marks in the files that the agent reads.
`measurement.mean` is what is there from the start, such as the names and descriptions of skills. `values.onInvoke` is
what is loaded only when a skill or command is used. The two are never added up. `values.separate` is the text of the
plugin's own agents, and of skills that run in one, which fill a context of their own, and `values.ifOpened` that of other files beside a skill, which
the agent may open or not.

- `PASSED`: counted. It is an estimate: every model cuts text into tokens its own way. `conditions.percent` is how many
  tokens were taken for 100 words and marks, for the model this agent uses.
- `NotApplicable`: there is no text to count.

The method has a name, `conditions.tokenizer`. A row counted by an older one is neither true nor false for this version:
`verify` says that it cannot be checked, and asks for a new report.

`values.notCounted` says what is missing from the count, such as the tool descriptions of an MCP server, or what hooks
add while the agent works. `check --run` measures the hooks' part.

## interference

**Does it get in the way of something else that is installed?** Always `NotAvailable`: this version does not measure it.

## efficacy

**Does it change what the model does?** `NotAvailable` unless the report came from `context-report run`, which asks models
the same thing with and without the artifact. It is the one row that is always `claimed`: another run gives other answers.
Look at `n` and at the interval, not only at the estimate.
