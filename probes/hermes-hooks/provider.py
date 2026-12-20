"""Scripted loopback Chat Completions; never invokes a hook or a skill."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading


def exercise(name, body, ref, concurrent=None, *, observe=None, user_message=None):
    from run_agent import AIAgent

    def manage(action, **kw):
        return "skill_manage", {"operations": [dict(name=name, action=action, **kw)]}

    plan = [("skill_view", {"name": "fixture-rule"}), None, manage("create", content=body), ("skill_view", {"name": name}),
            manage("patch", old_string="alpha", new_string="learned"),
            manage("write_file", file_path=ref, file_content="detail"),
            ("skill_view", {"name": name, "file_path": ref}),
            manage("write_file", file_path=ref, file_content="revised"), None]
    hints, topics = [], []
    waiting, resume = threading.Event(), threading.Event()

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if "messages" not in req:
                print("non-chat", self.path, sorted(req), flush=True)
                self.send_error(400)
                return
            if observe is not None:
                observe(req)
            hints.append("HSM_HINT" in json.dumps(req["messages"]))
            topics.append("HSM_TOPIC" in json.dumps(req["messages"]))
            index = len(hints)
            # Hold the review between read and patch for a foreground change.
            if concurrent and index == 5:
                waiting.set()
                assert resume.wait(10)
            step = plan[index - 1] if index <= len(plan) else None
            message = dict(role="assistant", content="Finished.")
            if step:
                fn = dict(name=step[0], arguments=json.dumps(step[1]))
                message.update(content=None, tool_calls=[dict(index=0, type="function",
                                                             id=f"call_{index}", function=fn)])
            stream = req.get("stream")
            choice = dict(index=0, finish_reason="tool_calls" if step else "stop")
            choice["delta" if stream else "message"] = message
            data = json.dumps(dict(id=f"fixture-{index}", created=1, model="fixture",
                                   object="chat.completion.chunk" if stream else "chat.completion",
                                   choices=[choice]))
            if stream:
                data = f"data: {data}\n\ndata: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
            self.end_headers()
            self.wfile.write(data.encode())

    with HTTPServer(("127.0.0.1", 0), Endpoint) as server:
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        try:
            agent = AIAgent(base_url=f"http://127.0.0.1:{server.server_port}/v1",
                            api_key="fixture", provider="custom", model="fixture",
                            api_mode="chat_completions", enabled_toolsets=["skills"],
                            max_iterations=8, skip_memory=True, skip_context_files=True,
                            quiet_mode=True, platform="cli" if user_message is not None else None)
            result = agent.run_conversation(user_message or "Review fixture instructions.")
            print("foreground", hints, result.get("completed"), flush=True)
            if concurrent:
                assert waiting.wait(15)
                try:
                    concurrent()
                finally:
                    resume.set()
            for review in threading.enumerate():
                if review.name == "bg-review":
                    review.join(35)
                    assert not review.is_alive()
            print("wire hint presence", hints, flush=True)
            assert len(hints) == len(plan) and result["completed"]
        finally:
            server.shutdown()
            serving.join()
    print("wire topic presence", topics, flush=True)
    if name == "fixture-restart":
        assert topics[:5] == [False] * 3 + [True] * 2
    else:
        assert not any(topics)
    return hints