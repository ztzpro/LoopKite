const $ = id => document.getElementById(id);
let session = null, controller = null;
const labels = {"run.started":"开始任务", "model.started":"请求模型", "model.first_token":"收到首字",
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
  for (const id of ["elapsed", "requests", "calls", "usage", "window", "compact"]) $(id).textContent = "—";
}
function example(label, prompt) {
  node("samples", "button", label).onclick = () => {$("prompt").value = prompt; $("prompt").focus();};
}
async function initialize() {
  const info = await (await fetch("/api/info")).json();
  $("mode").textContent = info.demo ? "离线演示" : "模型已配置";
  $("hint").textContent = info.demo ? "当前不调用模型。试试工具示例，普通消息会原样回显。" : "使用右侧工具处理任务。请勿输入患者资料或其他敏感信息。";
  for (const name of info.tools) node("tools", "li", name);
  example("计算 24 × 17", info.demo ? '/tool calculate {"left":24,"op":"*","right":17}' : "请使用工具计算 24 × 17");
  const search = info.tools.find(t => t.startsWith("search_"));
  if (search) example("检索文档", info.demo ? `/tool ${search} {"query":"筛选"}` : "文档中提到了哪些筛选步骤？请引用来源。");
  $("run").disabled = false;
}
$("reset").onclick = () => {
  session = null;
  $("thread").replaceChildren(intro);
  clearMetrics();
  $("state").textContent = "等待任务";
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
  if (item.event === "delta") output.textContent += item.text;
  if (item.event === "answer") output.textContent = item.text;
  if (item.event === "error") output.textContent = `运行失败：${item.type}`;
  if (item.event === "context.prepared") {
    $("window").textContent = `${item.estimated_input} / ${item.budget}`;
  }
  if (item.event === "context.overflow") {
    $("window").textContent = `${item.required} / ${item.budget}`;
  }
  if (item.event === "report") {
    const m = item.metrics;
    $("state").textContent = m.completed ? "任务结束" : "任务未完成";
    $("requests").textContent = m.model_calls;
    $("calls").textContent = m.tool_calls;
    $("compact").textContent = m.context.compacted_requests;
    if (m.usage) $("usage").textContent = `${m.usage.input_tokens} / ${m.usage.output_tokens}`;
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
document.querySelector("form").onsubmit = async e => {
  e.preventDefault();
  if (controller) return controller.abort();
  const text = $("prompt").value.trim();
  if (!text) return;
  controller = new AbortController();
  intro.remove();
  clearMetrics();
  $("state").textContent = "运行中";
  $("reset").disabled = true;
  $("run").textContent = "停止";
  $("prompt").value = "";
  node("thread", "article", text, "user");
  const output = node("thread", "article", "", "answer");
  try {
    const response = await fetch("/api/run", {method:"POST", headers:{"Content-Type":"application/json", "X-LoopKite":"1"},
      body:JSON.stringify({session,text}), signal:controller.signal});
    if (!response.ok) throw Error(response.status === 404 ? "会话已过期，请新建会话" : `请求失败 (${response.status})`);
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    while (true) {
      const {value,done} = await reader.read();
      if (done) break;
      buffer += value;
      const frames = buffer.split("\n\n");
      buffer = frames.pop();
      for (const frame of frames) consume(JSON.parse(frame.slice(6)), output);
    }
  } catch (err) {
    $("state").textContent = err.name === "AbortError" ? "已停止" : "请求失败";
    output.textContent += "\n" + (err.name === "AbortError" ? "已停止" : err.message);
  } finally {
    controller = null;
    $("run").textContent = "运行 ↗";
    $("reset").disabled = false;
    $("prompt").focus();
  }
};
initialize().catch(() => {$("mode").textContent = "服务不可用";});
