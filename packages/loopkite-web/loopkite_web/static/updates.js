// Update operations belong to the local operator, never the chat or the tool registry.
(() => {
  const dialog = $("update-dialog");
  let status, timer, restarting = false, retryUntil = 0;
  function message(text, error = false) {
    $("update-message").classList.toggle("error", error);
    $("update-message").textContent = text;
  }
  function show(data) {
    clearTimeout(timer);
    status = data;
    $("updates").hidden = false;
    $("updates").classList.toggle("available", data.available);
    $("current-version").textContent = `v${data.current}`;
    $("update-auto").checked = data.auto;
    const busy = data.phase !== "idle";
    $("update-check").disabled = $("update-auto").disabled = busy;
    $("update-install").disabled = busy;
    $("update-install").hidden = $("update-warning").hidden = !data.available || !data.can_install;
    $("release-info").hidden = !data.available;
    $("latest-version").textContent = `可用版本 v${data.latest}`;
    $("release-notes").textContent = data.changelog || "该版本未提供更新说明。";
    $("update-progress").hidden = data.phase !== "downloading";
    $("update-progress").value = data.percent;
    $("update-detail").textContent = data.can_install ? "自动检查间隔为 6 小时。只有确认后才下载和重启。" : "源码模式仅支持检查，请从源码更新。";
    if (data.phase === "restarting") {
      if (!restarting) retryUntil = Date.now() + 90000;
      restarting = true;
      message("正在重启，等待工作台重新连接…");
    } else if (restarting) {
      location.reload(); return;
    } else if (data.phase === "downloading") {
      message(data.percent === 100 ? "正在验证更新包…" : `正在下载更新 · ${data.percent}%`);
    } else if (data.phase === "checking") message("正在检查更新…");
    else if (data.error) message(data.error + (data.checked ? " 当前显示上次检查结果。" : ""), true);
    else if (data.available) message("发现新版本");
    else message(data.checked ? `已是最新版本 · ${new Date(data.checked * 1000).toLocaleString()}` : "尚未检查更新");
    if (busy) timer = setTimeout(refresh, 700);
  }
  async function request(action = "", body) {
    const response = await fetch("/api/update" + action, body ? {method:"POST", headers:headers(),body:JSON.stringify(body)} : {});
    const data = await response.json();
    if (!response.ok) throw Error(typeof data.detail === "string" ? data.detail : "请求失败");
    return data;
  }
  async function refresh() {
    try { show(await request()); }
    catch {
      if (restarting && Date.now() < retryUntil) timer = setTimeout(refresh, 1200);
      else message("无法连接工作台，请检查程序是否已启动。",true);
    }
  }
  $("updates").onclick = () => { dialog.showModal(); refresh(); };
  $("close-update").onclick = () => dialog.close();
  $("update-auto").onchange = async () => {
    try { show(await request("/settings",{auto:$("update-auto").checked})); }
    catch (err) { $("update-auto").checked = status.auto; message(err.message,true); }
  };
  $("update-check").onclick = async () => {
    $("update-check").disabled = $("update-install").disabled = true;
    message("正在检查更新…");
    try { show(await request("/check",{})); }
    catch (err) { show(status); message(err.message,true); }
  };
  $("update-install").onclick = async () => {
    if (controller) return message("请等待当前任务结束。",true);
    if (!confirm(`下载 v${status.latest} 并重启？未保存的会话和草稿将丢失。`)) return;
    $("update-install").disabled = true;
    try {
      await request("/install",{version:status.latest});
      show({...status,phase:"downloading",percent:0});
    } catch (err) { show(status); message(err.message,true); }
  };
  window.addEventListener("DOMContentLoaded", refresh);
})();
