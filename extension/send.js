chrome.runtime.onInstalled.addListener(() => {
  chrome.storage.local.setAccessLevel({accessLevel: "TRUSTED_CONTEXTS"});
  chrome.contextMenus.create({id: "selection", title: "Отправить выделенное в InkHub", contexts: ["selection"]});
  chrome.contextMenus.create({id: "url", title: "Отправить ссылку в InkHub", contexts: ["link"]});
});

async function send(tab, info) {
  const {server, token} = await chrome.storage.local.get(["server", "token"]);
  if (!server || !token) return chrome.runtime.openOptionsPage();
  const badge = text => chrome.action.setBadgeText({tabId: tab.id, text});
  await badge("…");
  try {
    const url = info?.linkUrl || tab.url;
    const data = {url, title: tab.title.slice(0, 500)};
    if (info?.selectionText) data.text = info.selectionText;
    else if (!info) {
      const [{result}] = await chrome.scripting.executeScript({
        target: {tabId: tab.id},
        func: () => (document.querySelector("article, main") || document.body).innerText
      });
      if (result?.trim()) data.text = result;
    }
    const response = await fetch(server + "/articles", {
      method: "POST", redirect: "error", credentials: "omit",
      headers: {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
      body: JSON.stringify(data), signal: AbortSignal.timeout(30000)
    });
    await badge(response.ok ? "OK" : "ERR");
  } catch {
    await badge("ERR");
  }
}
chrome.action.onClicked.addListener(tab => send(tab));
chrome.contextMenus.onClicked.addListener((info, tab) => send(tab, info));
