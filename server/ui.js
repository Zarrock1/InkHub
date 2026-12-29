const el = id => document.getElementById(id);
async function request(path, data) {
  const response = await fetch(path, {
    method: data ? "POST" : "GET", redirect: "error", credentials: "omit",
    headers: {"Authorization": "Bearer " + el("token").value, "Content-Type": "application/json"},
    body: JSON.stringify(data)
  });
  if (!response.ok) throw new Error("HTTP " + response.status);
  return response;
}
function action(fn) {
  return async event => {
    event.preventDefault();
    el("result").textContent = "Загрузка…";
    try {
      await fn();
      el("result").textContent = "";
    } catch (error) {
      el("result").textContent = error.message;
    }
  };
}
async function refresh() {
  const rows = await (await request("/library?q=" + encodeURIComponent(el("search").value))).text();
  el("library").replaceChildren();
  el("body").textContent = "";
  for (const row of rows.trimEnd().split("\n").filter(Boolean)) {
    const [id, position, revision, favorite, title] = row.split("\t");
    const li = document.createElement("li");
    const open = document.createElement("button");
    open.textContent = (favorite === "1" ? "★ " : "") + title;
    open.onclick = action(async () => el("body").textContent = await (await request("/articles/" + id)).text());
    const exportBook = document.createElement("button");
    exportBook.textContent = "EPUB";
    exportBook.onclick = action(async () => {
      const link = document.createElement("a");
      link.download = "inkhub-" + id + ".epub";
      link.href = URL.createObjectURL(await (await request("/epub/" + id)).blob());
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    });
    li.append(open, exportBook);
    el("library").append(li);
  }
}
el("refresh").onclick = el("search").onchange = action(refresh);
el("send").onsubmit = action(async () => {
  await request("/articles", {url: el("url").value, title: el("title").value, text: el("text").value});
  el("send").reset();
  await refresh();
});
