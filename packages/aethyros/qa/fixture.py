"""Loopback-only scripted test provider. Never a production dependency."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import sys
import time

class Handler(BaseHTTPRequestHandler):
    count=0
    measurements=[]

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            # A cancelled stream closes before the scripted provider finishes writing.
            pass
        finally:
            if hasattr(self, "sample"):
                self.sample["finished_ns"] = time.monotonic_ns()

    def do_GET(self):
        if self.path not in {"/count","/stats"}:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write((str(Handler.count) if self.path=="/count" else json.dumps(Handler.measurements)).encode())

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.count+=1
        raw=next((m["content"] for m in reversed(req["messages"]) if m["role"]=="user"), "")
        try: task=json.loads(raw)
        except (TypeError,ValueError): task={}
        self.sample = {"model":req.get("model"),"tool_count":len(req.get("tools",[])), "started_ns":time.monotonic_ns(),
                                     "output_limit":req.get("max_tokens",req.get("max_completion_tokens")),
                                     "system_head":next((str(m["content"])[:70] for m in req["messages"] if m["role"]=="system"),""),
                                     "user_head":str(raw)[:90], "contract":task.get("output_schema",{}).get("title")}
        Handler.measurements.append(self.sample)
        if raw in ("parity-expired", "parity-denied"):
            self.send_error(401 if raw == "parity-expired" else 403, "Synthetic credential rejection")
            return
        if task.get("objective") == "adaptive-drop-test" and self.sample["contract"] == "Epistemic":
            # The provider accepted the request, then closed before sending a response.
            self.close_connection = True
            return
        if task.get("objective") == "optional-drop-test" and self.sample["contract"] == "Flexibility":
            self.close_connection = True
            return
        if task.get("objective")=="quota-test":
            self.send_error(429,"Test provider quota")
            return
        schema=task.get("output_schema",{}).get("title")
        ids=[r["id"] for r in task.get("records",[])]
        answer={"answer":"Fixture comparison result.","findings":[{"statement":"The supplied record is present.","status":"observed","evidence_refs":ids}] if ids else [],
                "uncertainties":["Cause unknown."]}
        fields={
            "Pattern":{"patterns":[],"anomalies":[],"alternative_interpretations":[],"spurious_pattern_risks":[]},
            "Abstraction":{"abstraction_levels":["Observation","Principle"],"essential_properties":["Order"],"discarded_details":[],"general_principles":[],"transfer_examples":[],"transfer_limitations":[]},
            "Causal":{"hypotheses":[],"identification_limits":["No intervention."]},
            "Systems":{"components":["dispatch","receipt"],"edges":[{"source":"dispatch","target":"receipt","relationship":"precedes","status":"supported"}],"feedback_loops":[],"bottlenecks":[],"downstream_effects":[]},
            "Audit":{"critical_weaknesses":[],"missed_alternatives":[],"required_revisions":[],"audit_status":"limited"},
            "Epistemic":{"missing_sources":["Delivery commitment"],"contested_claims":[]},
            "Flexibility":{"revisions":[]},"Plan":{"selected":[],"decision":"stop","stopping_reason":"Insufficient evidence.","estimated_dispatches":0}}
        answer.update(fields.get(schema,{}))
        objective = task.get("objective", "")
        if objective == "preset-review-test" or objective.startswith("planner-"):
            prior = task.get("prior_findings") or {}
            if schema == "Answer":
                if "systems" in prior:
                    answer["answer"] = "Revised draft informed by systems analysis"
                else:
                    answer["answer"] = "Revised draft" if "previous_audit" in prior else "Initial draft"
            if schema == "Audit":
                revise = prior["synthesis"]["answer"] == "Initial draft"
                answer["audit_status"] = "revise" if revise else "pass"
                answer["required_revisions"] = ["Identify the accepted record."] if revise else []
            if schema == "Plan":
                option = {"planner-valid": "systems", "planner-repeat": "epistemic",
                          "planner-impossible": "pattern", "planner-invalid": "unregistered"}
                if objective in option:
                    answer.update(selected=[option[objective]], decision="continue", estimated_dispatches=3,
                                  stopping_reason="Check the permitted record context.")
        if objective == "Why did the parcel arrive late?":
            prior = task.get("prior_findings") or {}
            if schema == "Answer" and "release_violations" not in prior:
                answer.update(answer="Initial draft without evidence references.", findings=[], uncertainties=[])
            if schema == "Audit":
                answer["audit_status"] = "pass"
        if objective == "When did shipment A arrive?":
            prior = task.get("prior_findings") or {}
            if schema == "Answer" and "release_violations" not in prior:
                answer["findings"][0].update(status="supported", evidence_refs=ids[:1])
        if objective.startswith("verify-") and schema == "Answer":
            revised = "previous_draft" in (task.get("prior_findings") or {})
            answer["answer"] = "Revised draft" if revised else "Initial draft"
            if answer["findings"]:
                answer["findings"][0].update(statement="Revised claim." if revised else "Initial claim.", evidence_refs=ids[:1])
        if schema == "Verification":
            prior = task.get("prior_findings") or {}
            reject = objective in {"verify-reject-test", "verify-contradict-test"} and any(
                c["statement"] != "Revised claim." for c in prior.get("claims", []))
            rejected = "contradicted" if objective == "verify-contradict-test" else "unsupported"
            unclear = "verify-unclear" in objective
            # What the verifier received, so tests can confirm the compact payload.
            self.sample["records"] = ids
            self.sample["prior_keys"] = sorted(prior)
            answer = {"verdicts": [{"claim": claim["claim"],
                                    "verdict": "not_checkable" if unclear else rejected if reject else "supported",
                                    "reason": "Scripted verdict."} for claim in prior.get("claims", [])],
                      "missed_disagreements": []}
        if "Use the supplied records." in objective and schema == "Answer" and answer["findings"]:
            # Evaluation items: a stated claim probability for calibration.
            answer["findings"][0]["confidence"] = 0.8
        if schema == "Judgment":
            prior = task.get("prior_findings") or {}
            # What the judge received, so tests can confirm the blinded payload.
            self.sample["judge_input"] = raw
            claims = prior.get("answer_under_review", {}).get("claims", [])
            answer = {"verdict": "partially_correct" if objective.startswith("What color") else "correct", "overclaims": [],
                      "uncertainty_preserved": True, "claims": [{"claim": c["claim"], "truth": "true"} for c in claims],
                      "rationale": "Scripted judgment."}
        if schema == "Step":
            # duo worker: compute first, then answer citing the computation; other objectives answer at once.
            done = (task.get("prior_findings") or {}).get("steps", [])
            if objective.startswith("duo-compute") and not done:
                answer = {"thought": "Compute it exactly.", "action": "compute", "program": "result = 6 * 7"}
            elif objective.startswith("duo-compute"):
                answer = {"thought": "The computation gives 42.", "action": "answer", "answer": "42",
                          "claims": [{"statement": "6 x 7 = 42", "basis": "computed", "refs": ["step-1"]}]}
            else:
                answer = {"thought": "Known.", "action": "answer", "answer": "Fixture duo answer.",
                          "claims": [{"statement": "Fixture claim.", "basis": "model_knowledge"}]}
        if schema == "Intervention":
            system = " ".join(str(m["content"]) for m in req["messages"] if m["role"] == "system")
            answer = {"action": "release", "message": "Supported by the computation."} if "release gate" in system else {"action": "none"}
            self.sample["brain_model"] = req.get("model")
        if task.get("objective") == "repair-system-edge" and not any(
            m["role"] == "system" and "Previous output failed validation" in str(m["content"]) for m in req["messages"]
        ):
            answer["edges"][0]["target"] = "unknown-component"
        if task.get("objective") == "private-field-test":
            answer["private-test-sentinel"] = "extra"
        if task.get("objective") == "Compare conflicting delivery records." and schema == "Answer":
            answer["answer"] = ", ".join(sorted((task.get("prior_findings") or {}).keys()))
        data=json.dumps(answer) if schema else "Native Aethyros stream verified."
        if raw == "parity-follow-up":
            prior = [(m["role"], m.get("content")) for m in req["messages"][:-1]]
            recalled = ("user", "parity-remember-cobalt") in prior and ("assistant", data) in prior
            data = "Remembered cobalt." if recalled else "Missing conversation context."
        if task.get("objective")=="invalid-output-test": data="invalid"
        if task.get("objective") == "slow-response-test" or (
            task.get("objective") == "cancel-after-analysis-test" and schema == "Answer"
        ):
            time.sleep(2)
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        if task.get("objective")=="tool-call-test" or (objective == "verify-tool-test" and schema == "Verification"):
            call={"index":0,"id":"call_1","type":"function","function":{"name":"read","arguments":json.dumps({"filePath":"/etc/hosts"})}}
            for delta,stop in [({"role":"assistant","tool_calls":[call]},None),({},"tool_calls")]:
                event={"id":"fixture","object":"chat.completion.chunk","created":1,"model":req["model"],
                       "choices":[{"index":0,"delta":delta,"finish_reason":stop}]}
                if stop: event["usage"]={"prompt_tokens":19,"completion_tokens":9,"total_tokens":28}
                self.wfile.write(("data: "+json.dumps(event)+"\n\n").encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            return
        for idx,(part,stop) in enumerate([(data[:7],None),(data[7:],None),("","stop")]):
            delta={"content":part}
            if idx==0: delta["role"]="assistant"
            event={"id":"fixture","object":"chat.completion.chunk","created":1,"model":req["model"],
                   "choices":[{"index":0,"delta":delta,"finish_reason":stop}]}
            if stop: event["usage"]={"prompt_tokens":19,"completion_tokens":9,"total_tokens":28}
            self.wfile.write(("data: "+json.dumps(event)+"\n\n").encode())
            self.wfile.flush()
            time.sleep(.15 if schema else .85)
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self,*args):
        pass

if __name__=="__main__":
    ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler).serve_forever()

