"""Offline home-chat checks through the actual bridge, provider turn loop and journal."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from proto_mind import native_codex as codex
from proto_mind.native_agent import AgentRun, FULL_ACCESS_CONFIRMATION
from proto_mind.native_agent_contract import AgentContractError, build_agent_contract, validate_agent_contract
from proto_mind.native_bridge import NativeBackend
from proto_mind.native_workspace_tools import CATALOG, HOME_CATALOG, HOME_CONTROL_NAMES, WorkspaceTools, validate_arguments
from proto_mind.tests.test_native import FakeRPC


class HomeRPC(FakeRPC):
    def __init__(self, executable, home, workspace, *, full_access=False, computer_use=None):
        super().__init__(executable, home, workspace)
        if full_access:
            self.sandbox = {"type": "dangerFullAccess"}
        self.computer_use_tools = set()
        self.replies = []
        attrs = {"threadId": self.thread_id, "turnId": "turn"}
        call = dict(attrs, tool="pm_overview", arguments={}, callId="call")
        self.events[:0] = [
            {"method": "item/started", "params": dict(attrs, item=dict(call, id="call", type="dynamicToolCall", status="inProgress"))},
            {"method": "proto_mind/workspace_call", "params": {"id": 123, "params": call}},
            {"method": "item/completed", "params": dict(attrs, item=dict(call, id="call", type="dynamicToolCall", status="completed"))},
            {"method": "item/completed", "params": dict(attrs, item=dict(id="call", type="functionCallOutput",
                 name=call["tool"], namespace=None, output="Private synthetic response"))},
        ]

    def _send(self, message):
        self.replies.append(message)


class PairedMessengerRPC(HomeRPC):
    """Replays only public app-server events. No client or real messenger."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        meta = {"threadId": self.thread_id, "turnId": "turn"}
        call = dict(meta, tool="pm_open_messenger", arguments={"number":1,"service":"whatsapp"}, callId="call")
        self.events[0]["params"]["item"].update(call)
        self.events[1]["params"]["params"] = call
        self.events[2]["params"]["item"].update(call)
        self.events[3]["params"]["item"]["name"] = call["tool"]
        self.events[4:4] = [
            {"method":"item/"+stage, "params":dict(meta,item={"id":"pause1","type":"sleep","durationMs":18000})}
            for stage in ("started","completed")
        ] + [{"method":"item/completed", "params":dict(meta,item={
            "type":"functionCallOutput","name":"sleep","namespace":"clock",
            "id":"pause1","output":"Do not surface private output"})}]


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ids = dict(conversation_id=str(uuid4()), run_id=str(uuid4()))
        self.bridge = NativeBackend(self.root/"core", self.root/"state",
            subscription_factory=lambda path: codex.CodexSubscription(path, transport_factory=HomeRPC))
        self.addCleanup(self.bridge.close)
        self.params = dict(self.ids, provider="codex", text="Summarize my current tasks", cloud_consent=True,
                           access_mode="chat", workspace_tools_version=1, pm_control=True)
        self.calls = []

    def answer(self, event):
        if event["event"] != "workspace_tool":
            return
        self.calls.append(event)
        self.bridge.workspace_tools.resolve(dict(
            request_id=event["request_id"], call_id=event["call_id"],
            success=True, result={"name": "Private synthetic response"}, error=""))

    def test_codex_coordinator_respects_chat_policy_and_has_own_binding(self):
        with patch.object(codex.shutil, "which", return_value="/not-executed/codex"):
            result = self.bridge.process(self.params, self.answer, "live-test")
        rpc = self.bridge.subscription.rpc
        start, = [p for method, p in rpc.calls if method == "thread/start"]
        self.assertEqual(start["sandbox"], "read-only")
        self.assertIn("pm_overview", start["developerInstructions"])
        self.assertEqual(HOME_CATALOG.keys(), {tool["name"] for tool in start["dynamicTools"]})
        self.assertEqual([item["name"] for item in self.calls], ["pm_overview"])
        self.assertTrue(rpc.replies[0]["result"]["success"])
        self.assertNotIn("Private synthetic", json.dumps(result))
        self.assertIn("Hello operator", result["text"])
        self.assertIsNone(rpc.workspace_tools)
        link = self.bridge.subscription.threads.binding(self.ids["conversation_id"], None, mode="chat")
        self.assertEqual(link["instruction_contract_hash"], codex.current_instruction_contracts(control=True)["chat"])
        self.assertNotEqual(link["instruction_contract_hash"], codex.current_instruction_contracts()["chat"])

    def full_turn(self, *, control=True):
        grant = self.bridge.dispatch("agent_access", {
            "conversation_id": self.ids["conversation_id"], "mode": "full_access",
            "cloud_consent": True, "confirmation": FULL_ACCESS_CONFIRMATION,
        }, lambda _: None, "grant")
        params = dict(self.params, access_mode="full_access", agent_contract_version=3,
                      pm_control=control, access_token=grant["token"])
        with (patch.object(codex, "find_codex_executable", return_value="/not-executed/codex"),
              patch.object(codex, "discover_computer_use", return_value={})):
            return self.bridge.process(params, self.answer, "full-test")

    def test_paired_home_messenger_scope_and_clock_pause(self):
        from proto_mind.native_workspace_tools import MESSENGER_NAMES, PAIRED_MESSENGERS
        transports = []
        def factory(*args, **kwargs):
            transports.append(PairedMessengerRPC(*args,**kwargs))
            return transports[-1]
        self.bridge.subscription.transport_factory = factory
        self.params["pm_paired_messengers"] = True
        result = self.full_turn()
        self.assertIn("Hello operator",result["text"])
        self.assertEqual([c["name"] for c in self.calls], ["pm_open_messenger"])
        start, = [p for rpc in transports for method,p in rpc.calls if method=="thread/start"]
        self.assertEqual({tool["name"] for tool in start["dynamicTools"]} & HOME_CONTROL_NAMES, MESSENGER_NAMES)
        self.assertIn("pm_messenger_send",start["developerInstructions"])
        self.assertNotIn("pm_overview",start["developerInstructions"])
        self.assertNotEqual(codex.current_instruction_contracts(control=True)["full_access"],
                            codex.current_instruction_contracts(control=PAIRED_MESSENGERS)["full_access"])
        data = json.loads(next((self.root/"state/work_sessions").glob("*.json")).read_text())
        self.assertEqual(data["status"], "completed")
        self.assertEqual(set(data["agent_contract"]["tools"]["workspace"]["home"]), MESSENGER_NAMES)
        self.assertEqual([i["tool"] for i in data["tools"]], ["pm_open_messenger"])
        self.assertEqual([(e["duration_ms"],e["status"]) for e in data["work_log"]["entries"]
                          if e["kind"]=="pause"], [(18000,"completed")])
        self.assertNotIn("Do not surface private output",json.dumps(data))

    def test_chat_clock_is_display_only_and_does_not_relax_tool_checks(self):
        from proto_mind.native_progress import WorkLog
        from proto_mind.native_workspace_tools import home_requested
        self.bridge.subscription.transport_factory = PairedMessengerRPC
        with patch.object(codex.shutil,"which",return_value="/not-executed/codex"):
            result=self.bridge.process(self.params,self.answer,"chat-test")
        self.assertIn("Hello operator",result["text"])
        log = WorkLog(None,"chat")
        request = {"turnId":"t","item":{"id":"same","type":"sleep","durationMs":18000}}
        self.assertFalse(log.observe_pause("item/started",request,"wrong"))
        self.assertTrue(log.observe_pause("item/started",request,"t"))
        for invalid in (True,-1,0.5,"18",2**64):
            malformed = dict(request,item=dict(request["item"],durationMs=invalid))
            self.assertFalse(log.observe_pause("item/completed",malformed,"t"))
        for name,namespace,identifier in [("send","clock","same"),("sleep",None,"same"),("sleep","clock","other")]:
            echo={"type":"functionCallOutput","name":name,"namespace":namespace,"id":identifier}
            self.assertFalse(log.observe_pause("item/completed",dict(request,item=echo),"t"))
        for extra in ({"delegated_input":True},{"pm_control":False},{"pm_paired_messengers":"yes"},{"external_source":"bot"}):
            params={**self.params,"pm_paired_messengers":True,**extra}
            with self.assertRaises(ValueError):
                home_requested(params,mode="full_access",provider="codex",operator=False)
        with self.assertRaises(ValueError):
            home_requested(dict(self.params,pm_paired_messengers=True),mode="chat",provider="codex",operator=False)

    def test_full_home_overview_reaches_native_once_and_finishes(self):
        result = self.full_turn()
        self.assertEqual([r["name"] for r in self.calls], ["pm_overview"])
        self.assertIn("Hello operator", result["text"])
        journal = json.loads(next((self.root / "state/work_sessions").glob("*.json")).read_text())
        self.assertEqual(journal["status"], "completed")
        self.assertEqual([(i["tool"], i["status"]) for i in journal["tools"]],
                         [("pm_overview", "completed")])
        self.assertFalse(journal["computer_use_performed"])
        self.assertNotIn("Private synthetic response", json.dumps(journal))
        self.assertEqual(journal["agent_contract"]["tools"]["workspace"]["home"], sorted(HOME_CONTROL_NAMES))
        validate_agent_contract(journal["agent_contract"])
        self.assertNotIn("Private synthetic response", json.dumps(result))

    def test_full_ordinary_turn_still_rejects_home_activity(self):
        with self.assertRaisesRegex(codex.CodexConnectionError, "Unknown workspace tool activity"):
            self.full_turn(control=False)
        self.assertFalse(self.calls)

    def test_contract_freezes_only_the_issued_coordinator_names(self):
        channel = WorkspaceTools("turn", "home", lambda _: None, control=True)
        self.addCleanup(channel.cancel)
        plain = WorkspaceTools("turn", "ordinary", lambda _: None)
        self.addCleanup(plain.cancel)
        self.assertEqual(set(channel.home_tools), set(channel.catalog) - set(plain.catalog))
        self.assertEqual(plain.home_tools, ())
        opts = dict(model="fixture", reasoning_effort="high", computer_use=False)
        ordinary = build_agent_contract(self.root, version=3, **opts)
        self.assertNotIn("home", ordinary["tools"]["workspace"])
        validate_agent_contract(ordinary)
        for version in (1,2):
            with self.assertRaises(AgentContractError):
                build_agent_contract(self.root, version=version, home_tools=channel.home_tools, **opts)
        for names in ([], ["pm_screen_capture"], ["pm_overview", "pm_overview"], ["pm_list_tasks"],
                      ["pm_open_messenger", "unknown"], [None], True):
            bad = deepcopy(ordinary)
            bad["tools"]["workspace"]["home"] = names
            with self.assertRaises(AgentContractError):
                validate_agent_contract(bad)
        narrow = build_agent_contract(self.root, version=3, home_tools=("pm_overview",), **opts)
        run = AgentRun(self.root,lambda _:None)
        run.attach_contract(narrow)
        narrow["tools"]["workspace"]["home"].append("pm_messenger_send")
        with self.assertRaises(codex.CodexConnectionError):
            run.record({"id":"foreign","type":"dynamicToolCall","tool":"pm_messenger_send"},False)
        full = AgentRun(self.root,lambda _:None)
        full.attach_contract(build_agent_contract(self.root, version=3, home_tools=channel.home_tools, **opts))
        for i,name in enumerate(channel.home_tools):
            event = dict(id=str(i),type="dynamicToolCall",tool=name,arguments={"text":"private request"})
            full.record(event,False)
            full.record(dict(event,success=True,contentItems=["private reply"]),True)
        full.record(dict(id="browser",type="dynamicToolCall",tool="pm_list_browser_pages"),True)
        full.finish("completed")
        send = next(row for row in full.items.values() if row.get("tool") == "pm_messenger_send")
        self.assertEqual(send["activity"]["en"],"Send attempt")
        self.assertEqual(len(full.items),len(channel.home_tools)+1)
        self.assertNotIn("private request",json.dumps(full.receipt))
        self.assertNotIn("private reply",json.dumps(full.receipt))
        for tool in ("pm_screen_capture","pm_clip_frame","pm_record_replay","pm_send_anything", None):
            with self.assertRaises(codex.CodexConnectionError):
                full.record(dict(id="unknown",type="dynamicToolCall",tool=tool),False)

    def test_output_must_match_the_active_call_not_just_a_tool_name(self):
        channel = WorkspaceTools("turn", "chat", lambda _: None, control=True)
        self.addCleanup(channel.cancel)
        owner=("thread","turn")
        channel.set_active(owner)
        echo = dict(type="functionCallOutput",name="pm_overview",id="one",namespace=None)
        self.assertFalse(channel.owns_codex_output(owner,echo))
        with patch.object(channel,"call",return_value={}):
            self.assertTrue(channel.codex_call(dict(threadId="thread",turnId="turn",tool="pm_overview",callId="one",arguments={}))["success"])
        self.assertTrue(channel.owns_codex_output(owner,echo))
        for key,value in (("id","two"),("name","pm_side_window"),("namespace","other"),("type","commandExecution")):
            self.assertFalse(channel.owns_codex_output(owner,dict(echo,**{key:value})))
        channel.set_active(("thread","next"))
        self.assertFalse(channel.owns_codex_output(owner,echo))

    def test_messenger_tools_are_home_only_and_structured(self):
        ch=WorkspaceTools("turn","home",lambda _: None,control=True,restricted=True)
        self.addCleanup(ch.cancel)
        for service in ("whatsapp","telegram"):
            args=dict(service=service,number=1)
            self.assertEqual(validate_arguments("pm_open_messenger",args,ch.catalog),args)
            with self.assertRaises(ValueError):
                validate_arguments("pm_open_messenger",args,CATALOG)
        for name,args in [("pm_open_messenger",dict(service="telegram",number=True)),
                          ("pm_open_messenger",dict(service="other",number=1)),
                          ("pm_open_messenger",dict(service="whatsapp",number=1,url="unexpected")),
                          ("pm_messenger_read",dict(messenger_id="a",chat=None,limit=51)),
                          ("pm_messenger_chats",dict(messenger_id="a",query="a"*129)),
                          ("pm_messenger_send",dict(messenger_id="a",dialog_id="b",recipient="A",text="x"))]:
            with self.assertRaises(ValueError):
                validate_arguments(name,args,ch.catalog)

    def test_api_hidden_escalation_rejected_and_result_delivered(self):
        params = dict(self.params, provider="api", model="local-test",
                      api_connection={"format":"responses","key":"fixture","endpoint":"http://127.0.0.1:1/v1"})
        captures = []

        def exchange(transport, payload, responses, on_delta):
            captures.append(payload)
            if len(captures) == 1:
                return "", [], [{"id":"a","name":"pm_computer_action","arguments":"{}"},
                                {"id":"b","name":"pm_overview","arguments":"{}"}]
            return "Completed check", [], []

        with patch("proto_mind.native_api_tools.exchange", side_effect=exchange):
            result = self.bridge.process(params, self.answer, "test-request")
        self.assertEqual(len(captures), 2)
        self.assertEqual({row["name"] for row in captures[0]["tools"]}, HOME_CATALOG.keys())
        self.assertEqual(captures[0]["instructions"].count("Home catalog:"), 1)
        self.assertIn("Private synthetic", json.dumps(captures[1]["input"]))
        self.assertNotIn("Private synthetic", json.dumps(result))
        self.assertEqual([item["name"] for item in self.calls], ["pm_overview"])

    def test_reject_unscoped_requests(self):
        for change in ({"provider":"mock"}, {"workspace_root":str(self.root)}, {"external_source":"another"},
                       {"delegated_input":True}, {"branch_from":{"ref":{}}},
                       {"pm_control":"true"}, {"pm_control":1}, {"workspace_tools_version":0}, {"cloud_consent":False}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.bridge.process(dict(self.params, **change), self.answer, "never")
        self.assertFalse(self.calls)
        self.assertIsNone(self.bridge.subscription.rpc)

    def test_codex_replayed_call_is_not_a_second_assignment(self):
        channel = WorkspaceTools("turn", "chat", lambda _: None, control=True, restricted=True)
        self.addCleanup(channel.cancel)
        channel.set_active(("thread-1", "turn-1"))
        command = dict(threadId="thread-1", turnId="turn-1", tool="pm_create_task",
                       arguments=dict(title="First", project_path=None))
        with patch.object(channel, "call", return_value={"id": "first"}) as send:
            self.assertFalse(channel.codex_call(command)["success"])
            self.assertTrue(channel.codex_call(dict(command, callId="t1"))["success"])
            self.assertFalse(channel.codex_call(dict(command, callId="t1"))["success"])
            send.assert_called_once()

    def test_separate_catalogs(self):
        channel = WorkspaceTools("turn", "chat", lambda _: None, control=True, restricted=True)
        self.addCleanup(channel.cancel)
        self.assertNotIn("pm_overview", CATALOG)
        for key in ("pm_screen_capture","pm_document_read","pm_call_service","pm_browser_action"):
            self.assertNotIn(key, channel.catalog)
        for name, args in [("pm_side_window", {"number":True, "visible":True}),
                           ("pm_side_window", {"number":3, "visible":True}),
                           ("pm_manage_task", {"action":"delete"}),
                           ("pm_overview", {"provider":"attempt"})]:
            with self.assertRaises(ValueError):
                validate_arguments(name, args, channel.catalog)
