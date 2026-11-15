// The draft belongs to this dialog. Only a successful server response changes the live catalog.
const managerDialog = $("tool-dialog");
const toolLabels = {calculate:"计算器", delegate:"单个子任务", delegate_many:"并行子任务",
  read_text:"读取文件", create_text:"创建文件", search_documents:"检索文档", read_citation:"读取引用",
  search_literature:"文献检索", verify_quote:"核对引文", load_skill:"加载技能", search_tools:"查找工具"};
let draft, busyTools = false;

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function toolDetails(tool) {
  const detail = element("details");
  const title = element("summary", tool.name);
  if (tool.approval) title.append(element("small", "需审批"));
  if (tool.deferred) title.append(element("small", "按需加载"));
  detail.append(title, element("p", tool.description), element("pre", JSON.stringify(tool.parameters, null, 2)));
  return detail;
}
function renderTools(info) {
  $("tools").replaceChildren();
  $("catalog").replaceChildren();
  $("tool-count").textContent = info.tools.length;
  $("tool-warning").textContent = info.tool_warning;
  for (const tool of info.catalog) {
    const row = element("li");
    const link = element("button", toolLabels[tool.name] || tool.name);
    if (toolLabels[tool.name]) link.append(element("code", tool.name));
    if (tool.deferred) link.append(element("small", "按需"));
    link.title = tool.description;
    link.onclick = () => openTools(tool.name);
    row.append(link);
    $("tools").append(row);
    $("catalog").append(toolDetails(tool));
  }
  if (!info.tools.length) $("tools").append(element("li", "暂无可用工具"));
  $("manage-tools").disabled = $("tools-link").disabled = false;
}
function showCategory(name) {
  for (const button of $("tool-nav").children) {
    const selected = button.dataset.page === name;
    button.setAttribute("aria-pressed", String(selected));
    $("page-" + button.dataset.page).hidden = !selected;
  }
  $("tool-body").scrollTop = 0;
}
for (const button of $("tool-nav").children) button.onclick = () => showCategory(button.dataset.page);
function toolsStatus(text, error = false) {
  $("tool-status").textContent = text;
  $("tool-status").classList.toggle("error", error);
}
async function toolRequest(path, payload) {
  const res = await fetch("/api/tools" + path, {method:payload ? "POST" : "GET", headers:headers(), body:JSON.stringify(payload)});
  const data = await res.json();
  if (res.status === 409 && data.detail === "model_changed") {
    managerDialog.close();
    await initialize();
    resetSession();
    $("notice").textContent = "配置已在其他窗口更改，请重新打开工具管理。";
    throw Error("配置已更改");
  }
  if (!res.ok) throw Error(data.detail || "工具请求失败，请重试。");
  return data;
}
async function withTools(task) {
  if (busyTools) return;
  busyTools = true;
  $("tool-layout").inert = true;
  for (const key of ["tools-apply", "tools-close", "tools-cancel", "save-tools"]) $(key).disabled = true;
  try {
    await task();
  } catch (error) {
    toolsStatus(error.message, true);
  } finally {
    busyTools = false;
    $("tool-layout").inert = false;
    for (const key of ["tools-apply", "tools-close", "tools-cancel", "save-tools"]) $(key).disabled = false;
    $("tools-apply").disabled = !draft;
  }
}
function syncOptions() {
  $("worker-options").disabled = !$("workers").checked;
  $("rag-options").disabled = !$("rag").checked;
  $("medical-options").hidden = $("plugin").value !== "medical";
}
for (const key of ["workers", "rag", "plugin"]) $(key).onchange = syncOptions;
const flags = {calc:"calculate", workers:"workers", "read-file":"read", "create-file":"create", rag:"rag"};
async function openTools(focus) {
  if (controller || busyTools || !profile) return;
  draft = null;
  showCategory(focus ? "catalog" : "basic");
  toolsStatus("正在读取工具配置…");
  managerDialog.showModal();
  await withTools(async () => {
    draft = await toolRequest("");
    const config = draft.profile;
    for (const [id, key] of Object.entries(flags)) $(id).checked = config[key];
    for (const box of managerDialog.querySelectorAll("[data-tool]")) box.checked = !config.disabled.includes(box.dataset.tool);
    $("concurrency").value = config.concurrency;
    $("root-dir").value = config.root;
    $("doc-path").value = "";
    $("plugin").replaceChildren(new Option("不启用领域插件", ""));
    for (const name of draft.plugins) $("plugin").add(new Option(name === "medical" ? "Medical · 公开文献调研" : name, name));
    $("plugin").value = config.plugin;
    $("plugin").disabled = $("source-controls").hidden = draft.indexed;
    $("source-hint").textContent = draft.indexed ? "已挂载 SQLite 索引，请通过启动参数切换资料和插件。" :
      "支持 PDF、Markdown 和 TXT。应用时重新索引；移除来源不会删除原文件。检索片段可能发送给模型。";
    $("save-tools").checked = draft.persistent;
    $("save-tools").parentElement.hidden = !draft.persistent;
    syncOptions();
    renderDocuments();
    $("servers").replaceChildren();
    for (const server of config.servers) addServer(server);
    toolsStatus(profile.tool_warning || (session ? "应用后会开始新会话，并保留输入框中的草稿。" : ""));
    for (const detail of $("catalog").children) {
      detail.open = detail.querySelector("summary").firstChild.textContent === focus;
      if (detail.open) detail.scrollIntoView({block:"nearest"});
    }
  });
}
$("manage-tools").onclick = $("tools-link").onclick = () => openTools();
$("tools-close").onclick = $("tools-cancel").onclick = () => managerDialog.close();
managerDialog.oncancel = e => { if (busyTools) e.preventDefault(); };
function renderDocuments() {
  $("doc-list").replaceChildren();
  const documents = draft.profile.documents;
  const sources = draft.indexed ? Object.keys(draft.sources) : documents;
  sources.forEach((path, i) => {
    const row = element("li");
    const name = path.split(/[\\/]/).pop();
    const blocks = draft.sources[name];
    const label = element("span", name);
    label.title = path;
    label.append(element("small", blocks ? ` · ${blocks} 个片段` : " · 待索引"));
    row.append(label);
    if (!draft.indexed) {
      const remove = element("button", "移除");
      remove.onclick = () => {
        documents.splice(i,1);
        if (!documents.length) $("rag").checked = false;
        syncOptions(); renderDocuments();
      };
      row.append(remove);
    }
    $("doc-list").append(row);
  });
}
function addDocuments(paths) {
  if (!paths.length) return;
  const documents = draft.profile.documents;
  for (const path of paths) if (!documents.includes(path)) documents.push(path);
  $("rag").checked = true;
  $("doc-path").value = "";
  toolsStatus(""); syncOptions(); renderDocuments();
}
$("add-path").onclick = () => {
  const path = $("doc-path").value.trim().replace(/^"|"$/g, "");
  if (path) addDocuments([path]);
};
$("doc-path").onkeydown = e => { if (e.key === "Enter" && !e.isComposing) $("add-path").click(); };
function pick(kind) {
  return withTools(async () => {
    toolsStatus("请在本机选择窗口中确认…");
    const {paths} = await toolRequest("/pick/"+kind, {});
    toolsStatus("");
    if (kind === "documents") addDocuments(paths);
    else if (paths.length) $("root-dir").value = paths[0];
  });
}
$("pick-dir").onclick = () => pick("folder");
$("pick-docs").onclick = () => pick("documents");
function checkLabel(text, checked) {
  const label = element("label", null, "check");
  const box = element("input");
  box.type = "checkbox"; box.checked = checked;
  label.append(box,text);
  return label;
}
function addServer(server) {
  const area = element("div", null, "server");
  const row = element("div", null, "inline");
  const enabled = checkLabel("启用", server.enabled);
  const deferred = checkLabel("按需加载", server.deferred);
  const remove = element("button", "移除服务");
  const ns = element("input"), url = element("input");
  ns.placeholder = "服务名称，如 docs"; ns.value = server.namespace; ns.maxLength = 24;
  url.placeholder = "http://127.0.0.1:8001/mcp"; url.value = server.url;
  ns.setAttribute("aria-label", "MCP 服务名称"); url.setAttribute("aria-label", "MCP 服务地址");
  const find = element("button", "发现工具");
  const tools = element("div");
  row.append(enabled, deferred, remove);
  area.append(row, ns, url, find, tools);
  if (draft.failures.includes(server.namespace)) area.append(element("p", "连接失败，请重新发现工具。", "error"));
  function choices(list) {
    tools.replaceChildren();
    for (const item of list) {
      const option = checkLabel(item.name, server.allow.includes(item.name));
      option.firstChild.value = item.name;
      const row = element("div", null, "choice");
      row.append(option);
      if (item.parameters) {
        const details = toolDetails(item);
        details.querySelector("summary").textContent = "说明与参数";
        row.append(details);
      }
      tools.append(row);
    }
  }
  choices(server.allow.map(name => ({name})));
  enabled.onchange = () => server.enabled = enabled.firstChild.checked;
  deferred.onchange = () => server.deferred = deferred.firstChild.checked;
  tools.onchange = () => server.allow = [...tools.querySelectorAll("input:checked")].map(c => c.value);
  ns.oninput = () => server.namespace = ns.value.trim();
  url.oninput = () => { server.url = url.value.trim(); server.allow = []; tools.replaceChildren(); };
  remove.onclick = () => { draft.profile.servers.splice(draft.profile.servers.indexOf(server),1); area.remove(); };
  find.onclick = () => withTools(async () => {
    if (!/^[A-Za-z][A-Za-z0-9_-]{0,23}$/.test(server.namespace)) throw Error("服务名称以字母开头，可含数字、下划线或连字符。 ");
    toolsStatus("正在发现工具…");
    const result = await toolRequest("/discover", server);
    choices(result.tools); tools.onchange();
    toolsStatus(`发现 ${result.tools.length} 个工具，请勾选允许调用的工具。`);
  });
  $("servers").append(area);
}
$("add-server").onclick = () => {
  const server = {namespace:"",url:"",enabled:true,deferred:false,allow:[]};
  draft.profile.servers.push(server); addServer(server);
  $("servers").lastElementChild.querySelector('input[aria-label]').focus();
};
$("tools-apply").onclick = () => withTools(async () => {
  const c = draft.profile;
  for (const [id,key] of Object.entries(flags)) c[key] = $(id).checked;
  c.concurrency = Number($("concurrency").value);
  c.root = $("root-dir").value.trim().replace(/^"|"$/g, "");
  c.plugin = $("plugin").value;
  c.disabled = [...managerDialog.querySelectorAll("[data-tool]:not(:checked)")].map(box => box.dataset.tool);
  if (!Number.isInteger(c.concurrency) || c.concurrency < 1 || c.concurrency > 8) throw Error("最大并发数应为 1 到 8 之间的整数。");
  if ((c.read || c.create) && !c.root) throw Error("请先选择工作目录。");
  if (c.rag && !draft.indexed && !c.documents.length) throw Error("请先在知识库中添加文档。");
  if (c.servers.some(s => s.enabled && !s.allow.length)) throw Error("请先发现并勾选允许调用的 MCP 工具。");
  toolsStatus("正在应用工具配置…");
  const info = await toolRequest("", {profile:c,remember:$("save-tools").checked});
  resetSession(); applyInfo(info); managerDialog.close();
  $("notice").textContent = `工具已更新，当前可用 ${info.tools.length} 个。`;
});
function approvalEvent(item) {
  const modal = $("approval");
  if (item.event === "approval.closed") {
    if (modal.dataset.token === item.token) modal.close();
    return;
  }
  modal.dataset.token = item.token;
  $("approval-tool").textContent = `${item.tool} · ${item.destination}`;
  $("approval-args").textContent = JSON.stringify(item.arguments, null, 2);
  modal.showModal();
}
async function decide(allow) {
  const token = $("approval").dataset.token;
  $("approval").close();
  try {
    const res = await fetch("/api/approval", {method:"POST",headers:headers(),body:JSON.stringify({token,allow})});
    if (!res.ok) throw Error();
  } catch { $("notice").textContent = "审批已结束或服务不可用。"; }
}
$("approval").oncancel = e => { e.preventDefault(); decide(false); };
$("approval").onclose = () => { if (!$("approval").open) $("approval-args").textContent = ""; };
$("approve").onclick = () => decide(true);
$("reject").onclick = () => decide(false);
