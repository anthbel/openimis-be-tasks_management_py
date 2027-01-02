"""A lookup by node id answers a signed-in holder of the right the list query of the type checks, on every node type
of the module. A row reached through a relation is given under the checks of the type the relation starts from."""
import json

from graphene.relay import Node
from graphene_django import DjangoObjectType
from graphene_django.settings import graphene_settings
from graphql_relay import to_global_id

from core.gql_errors import FORBIDDEN, UNAUTHENTICATED
from core.models.openimis_graphql_test_case import BaseTestContext, openIMISGraphQLTestCase
from core.test_helpers import create_right_only_user, create_test_interactive_user
from tasks_management.models import Task, TaskDecision, TaskExecutor, TaskFlow, TaskFlowStep, TaskGroup

TASK, GROUP, FLOW = "gql_task_search_perms", "gql_task_group_search_perms", "gql_task_flow_search_perms"
# The right of each node type: the one its list query checks, None where it checks none.
RIGHTS = {
    "TaskGQLType": TASK,
    "TaskHistoryGQLType": TASK,
    "TaskGroupGQLType": GROUP,
    "TaskExecutorGQLType": GROUP,
    "TaskFlowGQLType": FLOW,
    "TaskFlowStepGQLType": FLOW,
    "TaskDecisionGQLType": None,
}
NODE = "query ($id: ID!) { node(id: $id) { id } }"


def node_types(module):
    """The names of the types of ``module`` the ``node`` field of the built schema reaches."""
    types = {name: getattr(built, "graphene_type", None)
             for name, built in graphene_settings.SCHEMA.get_type_map().items()}
    return {name for name, type_ in types.items()
            if isinstance(type_, type) and issubclass(type_, DjangoObjectType) and Node in type_._meta.interfaces
            and type_.__module__.split(".")[0] == module}


class NodeRightsTest(openIMISGraphQLTestCase):
    """Every caller but ``outsider`` executes the task, so that only the right tells them apart."""

    def setUp(self):
        super().setUp()
        admin = create_test_interactive_user(username="tnr_admin")
        self.callers = {name: create_right_only_user(f"tnr{index}", perms) for index, (name, perms) in enumerate(
            (("none", []), ("outsider", []), (TASK, [TASK]), (GROUP, [GROUP]), (FLOW, [FLOW])))}
        group = TaskGroup(code="tnr_group", completion_policy="ANY")
        group.save(user=admin)
        executors = [TaskExecutor(task_group=group, user=user)
                     for name, user in self.callers.items() if name != "outsider"]
        for executor in executors:
            executor.save(user=admin)
        flow = TaskFlow(code="tnr_flow", name="tnr")
        flow.save(user=admin)
        step = TaskFlowStep(flow=flow, task_group=group, order=1)
        step.save(user=admin)
        task = Task(source="tnr", status=Task.Status.ACCEPTED, business_event="tnr", task_group=group, flow=flow,
                    current_step=step, data={}, business_status={})
        task.save(user=admin)
        decision = TaskDecision(task=task, user=self.callers["none"], decision=TaskDecision.Decision.APPROVED)
        decision.save(user=admin)
        self.rows = {
            "TaskGQLType": task,
            "TaskHistoryGQLType": task.history.first(),
            "TaskGroupGQLType": group,
            "TaskExecutorGQLType": executors[0],
            "TaskFlowGQLType": flow,
            "TaskFlowStepGQLType": step,
            "TaskDecisionGQLType": decision,
        }

    def answer(self, query, caller=None, variables=None):
        """(HTTP status, error codes, data) of a request, by a caller who is not signed in when ``caller`` is None."""
        headers = {"HTTP_AUTHORIZATION": f"Bearer {BaseTestContext(user=self.callers[caller]).get_jwt()}"} \
            if caller else {}
        response = self.query(query, variables=variables, headers=headers)
        content = json.loads(response.content)
        codes = {(error.get("extensions") or {}).get("code") for error in content.get("errors") or []}
        return response.status_code, codes, content.get("data")

    def look_up(self, name, caller=None):
        node_id = to_global_id(name, str(self.rows[name].pk))
        status, codes, data = self.answer(NODE, caller, {"id": node_id})
        return status, codes, ((data or {}).get("node") or {}).get("id") == node_id

    def test_every_node_type_of_the_module_is_covered(self):
        self.assertEqual(node_types("tasks_management"), set(RIGHTS))

    def test_a_caller_who_is_not_signed_in_is_unauthenticated(self):
        for name in RIGHTS:
            with self.subTest(name):
                self.assertEqual(self.look_up(name), (401, {UNAUTHENTICATED}, False))

    def test_a_signed_in_caller_without_the_right_is_refused(self):
        for name, right in RIGHTS.items():
            for caller in {"none", TASK, GROUP, FLOW} - {right} if right else ():
                with self.subTest(name, caller=caller):
                    self.assertEqual(self.look_up(name, caller), (200, {FORBIDDEN}, False))

    def test_a_holder_of_the_right_reads_the_row(self):
        for name, right in RIGHTS.items():
            if right:
                with self.subTest(name):
                    self.assertEqual(self.look_up(name, right), (200, set(), True))

    def test_a_decision_is_read_by_who_sees_its_task(self):
        self.assertEqual(self.look_up("TaskDecisionGQLType", "none"), (200, set(), True))
        self.assertEqual(self.look_up("TaskDecisionGQLType", "outsider"), (200, set(), False))

    def test_a_relation_asks_for_no_right_of_its_own(self):
        executor = self.callers["none"].username
        queries = (
            (TASK, '{ task(source: "tnr") { edges { node { flow { code } currentStep { order } taskGroup { code '
                   'taskexecutorSet { edges { node { user { username } } } } } } } } }',
             ("tnr_flow", "tnr_group", executor)),
            (FLOW, '{ taskFlow(code: "tnr_flow") { edges { node { steps { taskGroup { code taskexecutorSet '
                   '{ edges { node { user { username } } } } } } } } } }', ("tnr_group", executor)),
            (GROUP, '{ taskGroup(code: "tnr_group") { edges { node { taskexecutorSet { edges { node '
                    '{ user { username } } } } } } } }', (executor,)),
        )
        for caller, query, shown in queries:
            with self.subTest(query):
                status, codes, data = self.answer(query, caller)
                self.assertEqual((status, codes), (200, set()))
                for name in shown:
                    self.assertIn(name, json.dumps(data))
