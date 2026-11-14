const $ = id => document.getElementById(id);
let session = null, controller = null, runId = null, stopped = false;
const children = new Map();
const trace = [];
let offline = false, profile;
$("export").onclick = () => {
  if (!trace.length) return;
  const url = URL.createObjectURL(new Blob([trace.join("\n") + "\n"], {type:"application/x-ndjson"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = `loopkite-${Date.now()}.jsonl`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
function renderAnswer(output, text) {
  output.textContent = text;
  if (!offline || !text.startsWith("[offline] [")) return;
  let results;
  try { results = JSON.parse(text.slice(10)); } catch { return; }
  if (!Array.isArray(results) || !results.length || !results.every(r => r && typeof r.status === "string" && r.job_id)) return;
  output.textContent = "";
  results.forEach((item, index) => {
    const section = document.createElement("div");
    section.className = "worker-result";
    const title = document.createElement("b");
    const state = {ok:"完成",error:"失败",cancelled:"已取消",timeout:"超时"};
    title.textContent = `子任务 ${index+1} · ${state[item.status] || item.status}`;
    const result = document.createElement("p");
    result.textContent = String(item.text ?? item.error ?? "未返回结果").replace(/^\[offline\] /, "");
    section.append(title, result);
    output.append(section);
  });
}
function controls(enabled) {
  $("controls").hidden = !enabled;
  $("keys").hidden = enabled;
  $("prompt").placeholder = enabled ? "补充指令后，选择纠偏或排队追问…" : "输入任务…";
}
async function sendControl(action) {
  const text = action === "cancel" ? "" : $("prompt").value.trim();
  if (!text && action !== "cancel") return $("prompt").focus();
  const current = controller;
  if (!runId || !current) {
    if (action === "cancel") current?.abort();
    return;
  }
  $("steer").disabled = $("follow").disabled = true;
  try {
    const res = await fetch("/api/control", {method:"POST", headers:{"Content-Type":"application/json", "X-LoopKite":"1"},
      body:JSON.stringify({session, run_id:runId, action, text})});
    if (controller !== current) return;
    if (!res.ok) throw Error(res.status === 429 ? "队列已满" : "任务已结束，输入仍保留");
    if (action !== "cancel") {
      if ($("prompt").value.trim() === text) $("prompt").value = "";
      $("notice").textContent = action === "steer" ? "已提交，下轮纠偏" : "追问已排队";
    } else $("notice").textContent = "正在停止…";
  } catch (error) {
    if (current === controller) {
      $("notice").textContent = error.message;
      if (action === "cancel") current.abort();
    }
  } finally {
    if (current === controller) $("steer").disabled = $("follow").disabled = false;
  }
}
$("steer").onclick = () => sendControl("steer");
$("follow").onclick = () => sendControl("follow_up");
const labels = {"workers.submitted":"分派子任务", "workers.finished":"收集结果","run.started":"开始任务", "model.started":"请求模型", "model.first_token":"收到首字",
  "model.finished":"模型返回", "tool.started":"调用工具", "tool.finished":"工具返回",
  "context.compacted":"压缩上下文", "context.overflow":"输入超出预算", "run.finished":"结束任务", "turn.finished":"本轮结束",
  "model.retrying":"等待重试", "input.applied":"应用追加指令"};
function node(parent, tag, text, style = "") {
  const el = document.createElement(tag);
  el.className = style;
  el.textContent = text;
  $(parent).append(el);
  return el;
}
function clearMetrics() {
  $("events").replaceChildren();
  stopped = false;
  children.clear();
  trace.length = 0;
  $("export").disabled = true;
  $("notice").textContent = "";
  $("jobs").textContent = "—";
  for (const id of ["elapsed", "requests", "calls", "usage", "window", "compact"]) $(id).textContent = "—";
}
function example(label, prompt) {
  node("samples", "button", label).onclick = () => {$("prompt").value = prompt; $("prompt").focus();};
}
function applyInfo(info) {
  profile = info;
  offline = info.demo;
  $("settings").hidden = !info.editable;
  $("mode").textContent = info.demo ? "离线演示" : info.configured ? info.name || "模型已配置" : "";
  $("missing").hidden = true;
  $("tools").replaceChildren();
  $("samples").replaceChildren();
  $("hint").textContent = info.demo ? "当前不调用模型。试试工具示例，普通消息会原样回显。" : "使用右侧工具处理任务。请勿输入患者资料或其他敏感信息。";
  for (const name of info.tools) node("tools", "li", name);
  example("计算 24 × 17", info.demo ? '/tool calculate {"left":24,"op":"*","right":17}' : "请使用工具计算 24 × 17");
  const search = info.tools.find(t => t.startsWith("search_"));
  if (search) example("检索文档", info.demo ? `/tool ${search} {"query":"筛选"}` : "文档中提到了哪些筛选步骤？请引用来源。");
  if (info.tools.includes("delegate_many")) {
    const tasks = [2, 3].map(n => '/tool calculate ' + JSON.stringify({op:"*",left:n,right:12}));
    example("并行计算", info.demo ? "/tool delegate_many " + JSON.stringify({tasks}) : "请分派两个子任务，分别计算 2×12 和 3×12，再汇总。");
  }
  $("run").disabled = false;
}
async function initialize() {
  const response = await fetch("/api/info");
  if (!response.ok) throw Error("服务不可用");
  applyInfo(await response.json());
}
function resetSession() {
  session = null;
  $("missing").hidden = true;
  $("thread").replaceChildren(intro);
  clearMetrics();
  $("state").textContent = "等待任务";
}
$("reset").onclick = () => {
  resetSession();
  $("prompt").value = "";
};
const intro = $("intro");
$("prompt").onkeydown = e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (!controller && !$("run").disabled) e.target.form.requestSubmit();
  }
};
function consume(item, output) {
  if (item.event === "session") session = item.id;
  // Only core telemetry carries a sequence number; never persist answer or delta frames.
  if (Number.isInteger(item.seq) && item.run_id) trace.push(JSON.stringify(item));
  if (item.event === "run.started" && !item.parent_id) {
    runId = item.run_id;
    controls(true);
  }
  if (item.parent_id) {
    if (item.event === "run.started") children.set(item.run_id, {id:children.size + 1, status:"running"});
    const child = children.get(item.run_id);
    if (child && item.event === "run.finished") child.status = item.status;
    $("jobs").textContent = `${[...children.values()].filter(c => c.status === "ok").length} / ${children.size}`;
    if (child && (item.event === "run.started" || item.event === "run.finished")) {
      const states = {running:"执行中", ok:"完成", cancelled:"已取消", error:"失败"};
      node("events", "li", `子任务 ${child.id} · ${states[child.status]}`, "child");
    }
    return; // Child clocks and token windows are independent of the parent's timeline.
  }
  if (item.event === "run.finished") {
    runId = null;
    controls(false);
    stopped = item.status === "cancelled";
    if (stopped) output.textContent += "\n已停止";
  }
  if (item.event === "delta") output.textContent += item.text;
  if (item.event === "answer") renderAnswer(output, item.text);
  if (item.event === "error") output.textContent = `运行失败：${item.type}`;
  if (item.event === "context.prepared") {
    $("window").textContent = `${item.estimated_input} / ${item.budget}`;
  }
  if (item.event === "context.overflow") {
    $("window").textContent = `${item.required} / ${item.budget}`;
  }
  if (item.event === "report") {
    const m = item.metrics;
    $("export").disabled = trace.length === 0;
    $("state").textContent = stopped ? "已停止" : m.completed ? "任务结束" : "任务未完成";
    $("requests").textContent = m.model_calls;
    $("calls").textContent = m.tool_calls;
    $("compact").textContent = m.context.compacted_requests;
    if (m.usage) $("usage").textContent = `${m.usage.input_tokens} / ${m.usage.output_tokens}${m.missing_usage ? "（部分）" : ""}`;
    if (m.children.runs) $("jobs").textContent = `${m.children.completed} / ${m.children.runs}`;
  }
  if (labels[item.event]) {
    const states = {denied:"未批准", blocked:"策略拒绝", timeout:"超时", invalid:"参数无效",
      error:"失败", cancelled:"已取消", retry:"服务繁忙", unavailable:"工具不可用"};
    const extra = item.delay != null ? ` · ${item.delay} s` : item.name ? ` · ${item.name}` : "";
    const label = labels[item.event] + extra + (states[item.status] ? ` · ${states[item.status]}` : "");
    const row = node("events", "li", label);
    const time = document.createElement("time");
    time.textContent = `${(item.elapsed*1000).toFixed(0)} ms`;
    row.append(time);
    $("elapsed").textContent = time.textContent;
  }
  $("thread").scrollTop = $("thread").scrollHeight;
}
const dialog = $("model-dialog");
function modelStatus(text, error = false) {
  $("settings-status").classList.toggle("error", error);
  $("settings-status").textContent = text;
}
function updateForm() {
  const demo = $("demo-mode").checked;
  $("connection").hidden = $("connection").disabled = $("test-model").hidden = demo;
  $("api-key").placeholder = profile.has_key && $("base-url").value.trim().replace(/\/+$/, "") === profile.base_url
    ? "留空沿用当前密钥" : "可选，仅在本次服务运行期间使用";
  $("demo-help").hidden = !demo;
  modelStatus("");
}
$("settings").onclick = $("configure").onclick = () => {
  $("demo-mode").checked = profile.demo;
  $("live-mode").checked = !profile.demo;
  $("base-url").value = profile.base_url;
  $("model-name").value = profile.name;
  $("remember").checked = profile.remember;
  $("switch-warning").hidden = !session;
  updateForm();
  dialog.showModal();
  if (!profile.demo) $(profile.name && profile.base_url ? "api-key" : "base-url").focus();
};
$("model-form").oninput = event => {
  if (event.target === $("base-url")) $("api-key").value = "";
  updateForm();
};
$("close-settings").onclick = $("cancel-settings").onclick = () => dialog.close();
dialog.oncancel = e => { if ($("model-options").disabled) e.preventDefault(); };
dialog.onclose = () => { $("api-key").value = ""; $("prompt").focus(); };
function headers() {
  return {"Content-Type":"application/json", "X-LoopKite":"1", "X-LoopKite-Revision":profile.revision};
}
async function configure(test) {
  if (!$("model-form").reportValidity() || $("model-options").disabled) return;
  const config = $("demo-mode").checked ? {demo:true} : {
    base_url:$("base-url").value.trim(), name:$("model-name").value.trim(),
    api_key:$("api-key").value.trim() || null, remember:$("remember").checked
  };
  const busy = ["model-options", "test-model", "apply-model", "cancel-settings", "close-settings"];
  busy.forEach(id => $(id).disabled = true);
  modelStatus(test ? "正在测试连接…" : "正在应用设置…");
  try {
    const res = await fetch(test ? "/api/model/test" : "/api/model", {
      method:"POST", headers:headers(), body:JSON.stringify(config)
    });
    const data = await res.json();
    if (!res.ok) {
      if (data.detail === "model_changed") {
        await initialize();
        resetSession();
        dialog.close();
        $("notice").textContent = "模型设置已在其他窗口更改，请确认后重试。";
        return;
      }
      return modelStatus(data.detail, true);
    }
    if (test) return modelStatus("连接成功");
    resetSession();
    applyInfo(data);
    dialog.close();
    $("notice").textContent = $("prompt").value.trim() ? "设置已应用。确认内容后请重新发送。" : "设置已应用";
  } catch {
    modelStatus("无法连接工作台，请检查本地服务。", true);
  } finally {
    busy.forEach(id => $(id).disabled = false);
  }
}
$("test-model").onclick = () => configure(true);
$("model-form").onsubmit = e => { e.preventDefault(); configure(false); };
$("composer").onsubmit = async e => {
  e.preventDefault();
  if (controller) return sendControl("cancel");
  const text = $("prompt").value.trim();
  if (!text || !profile) return;
  if (!profile.configured) {
    $("missing").hidden = false;
    $("prompt").focus();
    return;
  }
  controller = new AbortController();
  $("reset").disabled = $("settings").disabled = true;
  $("run").textContent = "停止";
  $("notice").textContent = "";
  let output;
  try {
    const response = await fetch("/api/run", {method:"POST", headers:headers(),
      body:JSON.stringify({session,text}), signal:controller.signal});
    if (response.status === 409) {
      const {detail} = await response.json();
      if (detail === "model_not_configured" || detail === "model_changed") {
        await initialize();
        resetSession();
        $("missing").hidden = profile.configured;
        if (profile.configured) $("notice").textContent = "模型设置已更改，请确认后重新发送。";
        return;
      }
    }
    if (!response.ok) throw Error(response.status === 404 ? "会话已过期，请新建会话" : `请求失败 (${response.status})`);
    intro.remove();
    clearMetrics();
    $("state").textContent = "运行中";
    if ($("prompt").value.trim() === text) $("prompt").value = "";
    node("thread", "article", text, "user");
    output = node("thread", "article", "", "answer");
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "", completed = false;
    while (true) {
      const {value,done} = await reader.read();
      if (done) break;
      buffer += value;
      const frames = buffer.split("\n\n");
      buffer = frames.pop();
      for (const frame of frames) {
        const event = JSON.parse(frame.slice(6));
        consume(event, output);
        if (event.event === "report") completed = true;
      }
    }
    if (!completed) throw Error('连接中断，任务可能尚未完成');
  } catch (err) {
    $("state").textContent = err.name === "AbortError" ? "已停止" : "请求失败";
    const message = err.name === "AbortError" ? "已停止" : err.message;
    if (output) output.textContent += "\n" + message;
    else $("notice").textContent = message;
  } finally {
    runId = null;
    controls(false);
    if (output) $("notice").textContent = "";
    $("steer").disabled = $("follow").disabled = false;
    controller = null;
    $("run").textContent = "运行 ↗";
    $("reset").disabled = $("settings").disabled = false;
    $("prompt").focus();
  }
};
initialize().catch(() => {$("mode").textContent = "服务不可用";});
