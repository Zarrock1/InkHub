const server = document.querySelector("#server");
const token = document.querySelector("#token");
const status = document.querySelector("output");
chrome.storage.local.get("server").then(settings => server.value = settings.server || "");
document.querySelector("form").onsubmit = async event => {
  event.preventDefault();
  const url = new URL(server.value);
  if (url.protocol !== "https:" || url.username || url.password || url.pathname !== "/" || url.search || url.hash) {
    status.textContent = "Укажите адрес HTTPS без пути";
    return;
  }
  if (!await chrome.permissions.request({origins: [url.origin + "/*"]})) return;
  await chrome.storage.local.set({server: url.origin, token: token.value});
  token.value = "";
  status.textContent = "Сохранено";
};
