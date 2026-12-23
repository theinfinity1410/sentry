"use strict";
const examples = {
  allow: {id:"#01",left1:"tool_call",right1:"lookup_invoice",left2:"policy",right2:"ALLOW",left3:"tool_result",right3:"total: 240.00",badge:"✓",note:"An allowed lookup returns its recorded result."},
  deny: {id:"#02",left1:"tool_call",right1:"send_email",left2:"policy",right2:"DENY",left3:"tool_result",right3:"not executed",badge:"!",note:"The tool isn’t on the policy’s allowlist."},
  replay: {id:"#03",left1:"trace_read",right1:"recorded call",left2:"args_hash",right2:"MATCH",left3:"final_answer",right3:"byte-identical",badge:"↺",note:"Recorded tool results reproduce the answer."}
};
const inspector = document.querySelector("#trace");
const fields = Array.from(inspector.querySelectorAll("[data-trace]"));
const buttons = Array.from(inspector.querySelectorAll("button[data-example]"));
for (const button of buttons) {
  button.addEventListener("click", () => {
    const key = button.dataset.example;
    inspector.dataset.mode = key;
    for (const item of buttons) item.setAttribute("aria-pressed", String(item === button));
    for (const field of fields) field.textContent = examples[key][field.dataset.trace];
  });
}

function drawTrace() {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  for (const path of inspector.querySelectorAll(".signal")) {
    const length = path.getTotalLength();
    path.animate([
      { strokeDasharray: String(length), strokeDashoffset: String(length) },
      { strokeDasharray: String(length), strokeDashoffset: "0" }
    ], { duration: 450, delay: path.classList.length > 1 ? 450 : 0, fill: "backwards" });
  }
}
for (const control of document.querySelectorAll('[href="#trace"], [data-example]')) {
  control.addEventListener("click", drawTrace);
}
