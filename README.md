# openIMIS Backend tasks_management reference module
This repository holds the files of the openIMIS Backend Task Managemet reference module.
It is dedicated to be deployed as a module of [openimis-be_py](https://github.com/openimis/openimis-be_py).

## ORM mapping:
* task_management_task, task_management_historicaltask > Task
* task_management_taskgroup, task_management_historicaltaskgroup > TaskGroup
* task_management_taskexecutor, task_management_historicaltaskexecutor > TaskExecutor
* task_management_taskflow, task_management_historicaltaskflow > TaskFlow
* task_management_taskflowstep, task_management_historicaltaskflowstep > TaskFlowStep
* task_management_taskdecision, task_management_historicaltaskdecision > TaskDecision

## GraphQl Queries
* task, taskGroup, taskExecutor, taskFlow, taskDecision, taskAssignmentTargets

A lookup by node id (`node(id)`) needs the right its list query checks: the task right for a task and its history, the
task group right for a group and an executor, the task flow right for a flow and a step. A decision is read by who sees
its task.

## Data masking
Tasks hold copies of the data of the entities they act on (`data`, `json_ext`, `businessData`, and the
entity's string in `entityString`). The module masks them with the masks other modules register through
`core.data_masking.MaskingClassRegistryPoint` for the models `Task` and `HistoricalTask`:
- for a reader without the masked-data right (`core` 900101), a task and a task history row are masked on
  every path reaching them (`task`, `taskHistory`, `TaskGroup.taskSet`, `TaskDecision.task`, `TaskFlow.tasks`,
  any other nested path), once per object, before any field is read; `businessData` is serialized from the
  masked `data`;
- the mask receives the task with its `entity_string` attribute set to the entity's string, so it may mask
  it like any other field;
- while a mask is registered, the `entityString_Icontains` filter of `task` and `taskHistory` is refused to a
  reader without the masked-data right.
- while a Task or HistoricalTask mask is registered, the `orderBy` terms of every ordered connection of the
  module (`task`, `taskHistory`, `taskGroup`, `taskExecutor`, `taskFlow`, `taskDecision`) whose path traverses a
  JSON field (the task's `data` or `json_ext`, or those of a task reached through a relation), follows a relation
  to another module's model (`userCreated_Username`, the rows another module attaches to a task) or names no
  field are left out for a reader without the masked-data right (logged at info); the primary key orders last.
  The fields of the module's own models order for every reader, through its relations included
  (`taskGroup_Code`).

With no mask registered, tasks are returned as stored.

## Services
- Task
  - create
  - update
  - delete
  - complete_task
  - resolve_task
- TaskGroup
  - create
  - update
  - delete
- TaskExecutor
  - create
  - update
  - delete
- CheckerLogicServiceMixin
  - create
  - update
  - delete
- on_task_complete_service_handler

## Configuration options (can be changed via core.ModuleConfiguration)
* gql_task_group_search_perms: 190001
* gql_task_group_create_perms: 190002
* gql_task_group_update_perms: 190003
* gql_task_group_delete_perms: 190004
* gql_task_search_perms: 191001
* gql_task_create_perms: 191002
* gql_task_update_perms: 191003
* gql_task_delete_perms: 191004
* gql_task_flow_search_perms: 192001
* gql_task_flow_create_perms: 192002
* gql_task_flow_update_perms: 192003
* gql_task_flow_delete_perms: 192004
* default_executor_event: default
* flow_ineligible_sources: claim_sampling
* flow_batch_sources: import_valid_items, import_group_valid_items

## openIMIS Modules Dependencies
- core

## Layered task approvals (approval flows)
A TaskFlow is a reusable, ordered sequence of TaskFlowSteps. Each step points at a
TaskGroup used as its executor pool, and may override that group's completion
policy (ALL / ANY / N+threshold) or inherit it. A task following a flow advances
step by step - `Task.flow` and `Task.current_step` track its position, and
`Task.task_group` is kept pointing at the active step's pool so existing
executor-based visibility and filtering keep working unchanged. Every vote is
recorded in TaskDecision, an insert-only ledger, before the step is evaluated.

A task reaches a flow one of two ways:
- **Automatically**, when its `source` is bound to a flow's `task_sources`
  (`TaskFlow.json_ext.task_sources`) - the flow is matched at task creation time,
  ahead of the legacy task-group source binding.
- **Manually**, via `updateTask(flowId: ...)` on an existing task - it is parked
  on the flow's first step, with its task group derived from that step's pool.
  `updateTask(detachFlow: true)` returns a task to a flat, group-only task.
  Both are refused once the task carries a TaskDecision, since decisions are
  recorded against the flow it was on.

TaskFlow is versioned via HistoryBusinessModel: editing a flow's steps replaces
it (a new head version is created, the old one is superseded), so tasks already
mid-review keep following the version they started on and only new tasks bind to
the new head.

**Role-rights (192001-192004) are not provisioned by a migration.** Like the
rest of this module's rights, `insert_role_right_for_system` is a deliberate
no-op - core assigns rights from the Roles administration UI at deployment
time, not from module code. A fresh deployment must grant these four rights to
the appropriate roles there before any approval-flow screen becomes usable to
anyone but a superuser.

**Per-record batch sources follow flows too, on a separate path.**
`flow_batch_sources` (`import_valid_items`, `import_group_valid_items`) lists
sources that submit a per-record verdict - `{ACCEPT: [...], REJECT: [...]}` -
instead of one verdict for the whole task. A batch task's step evaluates by
*reviewers who have voted*, not by counting approvals of a single subject:
each `TaskDecision` is recorded per record per step, a record rejected at any
step stays rejected for the rest of the flow, and the step (and the task)
advances once enough distinct reviewers have submitted a verdict to satisfy
the step's policy - the same ALL/ANY/N+threshold policies as a whole-task
step. `flow_rejected_record_ids(task)` gives the consumer module the set of
record ids rejected anywhere along the flow; the module applies its business
action once, at task completion, to everything in the upload except those -
mirroring the flat behaviour where a rejected row is simply left out.

**Not every task source can join a flow.** `flow_ineligible_sources` lists
sources whose resolution is genuinely incompatible with either flow path -
claim sampling (`claim_sampling`) does not fit the per-task or per-record
verdict shape the flow engine expects. A flow match against one of these
sources is skipped at creation, and a manual `updateTask(flowId: ...)`
against one of their tasks is rejected.

## Creating execution action handlers and business event handlers
When user action specified by the task is being passed to backend, the task service sends ``task_service.resolve_task`` 
signal. The approach for handler is to bind to ``after`` signal and check the specific ``executor_action_event`` of the 
task. The same approach is used for business event handlers, being required to bind on ``task_service.complete_task``.

```Python
# in signals.py in any module
def bind_service_signals():
    bind_service_signal(
        'task_service.resolve_task',
        handler_hook,
        bind_type=ServiceSignalBindType.AFTER
    )

def handler_hook(**kwargs):
    pass
```

## Creating tasks for BaseService implementations
CheckerLogicServiceMixin allows implementations of ``core.services.BaseService`` to generate tasks for create, update 
and delete actions. this adds create_<action>_task methods to the service, with the same API as the <action> methods.
Additionally the ``on_task_complete_service_handler`` service method allows to generate ``complete_task`` handlers for
``core.services.BaseService`` implementations. 

```Python
# In service definition
class ExampleService(BaseService, CheckerLogicServiceMixin):
    ...

# to create a task instead of performing create operation, instead of:
# ExampleService(user).create(data)
ExampleService(user).create_create_task(data)
`
#in signals.py (any module, but the same module as service preferred)
def bind_service_signals():
    bind_service_signal(
        'task_service.complete_task',
        on_task_complete_service_handler(ExampleService),
        bind_type=ServiceSignalBindType.AFTER
    )
```

When the task is completed, the handler runs the approved operation of the service in a savepoint:
- an update task is refused when the entity no longer holds the values the task recorded in `current_data` when it
  was created (another write changed it since), so the approval does not overwrite that write. The comparison runs
  when the service saves the entity (a `pre_save` receiver, `check_approved_update`): it locks the entity's row,
  after any lock the service took first, and reads it, so a write committed while the approval waited is seen;
- a refusal by the service, an error result (`{'success': False, ...}`) or an exception, rolls back what the
  operation wrote.

A refused task ends `FAILED` instead of `COMPLETED`, with the reason under `completion_error` of its `json_ext`.
