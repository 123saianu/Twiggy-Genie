const $ = (id) => document.getElementById(id);
let token = sessionStorage.token,
  mode,
  busy = false,
  speak = false,
  profile,
  monitor;
function el(parent, tag, text, cls = "") {
  const x = document.createElement(tag);
  x.textContent = text;
  x.className = cls;
  parent.append(x);
  return x;
}
async function api(path, data, method = data ? "POST" : "GET") {
  const r = await fetch("/api/" + path, {
    method,
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
  if (!r.ok) {
    const err = await r.json();
    throw Error(
      typeof err.detail === "string"
        ? err.detail
        : "Check your entries and try again.",
    );
  }
  return r.headers.get("content-type").includes("event-stream") ? r : r.json();
}
async function stream(r, fn) {
  let buf = "";
  for await (const chunk of r.body.pipeThrough(new TextDecoderStream())) {
    const a = (buf + chunk).split("\n\n");
    buf = a.pop();
    for (const row of a)
      if (row.startsWith("data: ")) fn(JSON.parse(row.slice(6)));
  }
}
function render(c) {
  $("lines").replaceChildren();
  $("count").textContent = c.items.reduce((a, b) => a + b.quantity, 0);
  $("total").textContent = c.total
    ? "Total  ·  ₹" + c.total + "   /   " + c.eta_minutes + " min"
    : "";
  $("actions").hidden = !c.items.length;
  if (!c.items.length) {
    const empty = el($("lines"), "div", "", "empty");
    empty.innerHTML =
      '<svg viewBox="0 0 180 130"><circle cx="90" cy="65" r="60" fill="#fff2dd"/><g fill="none" stroke="#382642" stroke-width="4" stroke-linecap="round"><path d="M67 48q-10-8 0-17m22 15q-10-8 0-17m21 19q-10-8 0-17"/><path fill="#f77546" d="M32 57h116q-5 52-58 52T32 57Z"/><path d="M68 110h44M79 82q11 12 22 0M67 72v3m46-3v3"/></g></svg>';
    el(empty, "b", "Your bowl is empty");
    el(empty, "p", "Ask Genie to add a dish.");
  }
  for (const i of c.items) {
    let line = el($("lines"), "div", "");
    el(line, "b", i.quantity + " × " + i.name + " · ₹" + i.price * i.quantity);
    el(line, "p", i.restaurant + " · Spice " + i.spice_level + "/5");
    el(line, "div", "Listed allergens · " + (i.allergens.join(", ") || "None"));
  }
}
async function refresh() {
  profile = await api("profile");
  $("profile").textContent = profile.city + " ▾";
  $("prefs").textContent =
    profile.address +
    " · " +
    profile.city +
    "\n" +
    profile.diet +
    " · ₹" +
    profile.budget +
    " budget" +
    (profile.allergens.length ? "\nAvoid " + profile.allergens.join(", ") : "");
  $("auth").textContent = sessionStorage.member ? "Sign out" : "Sign in";
  render(await api("tools/view_cart", {}));
}
function modal(m) {
  mode = m;
  $("title").textContent = {
    login: "Sign in",
    signup: "Create account",
    profile: "Delivery preferences",
  }[m];
  $("creds").hidden = $("creds").disabled = m === "profile";
  $("details").hidden = $("details").disabled = m === "login";
  $("toggle").hidden = m === "profile";
  $("toggle").textContent = m === "login" ? "Create account" : "Sign in";
  $("save").textContent =
    m === "profile" ? "Save preferences" : $("title").textContent;
  for (const k of [
    "city",
    "diet",
    "budget",
    "address",
    "allergens",
    "lat",
    "lng",
  ])
    $("settings").elements[k].value = profile[k];
  $("error").textContent = "";
  $("modal").showModal();
}
$("settings").onsubmit = async (e) => {
  e.preventDefault();
  const { email, password, ...p } = Object.fromEntries(new FormData(e.target));
  if (p.city) {
    p.budget = Number(p.budget);
    for (const k of ["lat", "lng"]) p[k] = p[k] === "" ? null : Number(p[k]);
    p.allergens = p.allergens
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean);
  }
  try {
    if (mode === "profile") await api("profile", p, "PUT");
    else {
      sessionStorage.token = (
        await api(mode, { email, password, profile: p })
      ).token;
      sessionStorage.member = "yes";
    }
    location.reload();
  } catch (e) {
    $("error").textContent = e.message;
  }
};
$("profile").onclick = () => modal("profile");
$("auth").onclick = async () => {
  if (!sessionStorage.member) return modal("login");
  await api("logout", {});
  sessionStorage.clear();
  location.reload();
};
$("toggle").onclick = () => modal(mode === "login" ? "signup" : "login");
$("close").onclick = () => $("modal").close();
const messages = $("messages");
function scrollEnd() {
  $("feed").scrollTop = $("feed").scrollHeight;
}
async function watch(o) {
  if (monitor === o.order_id) return;
  monitor = o.order_id;
  await stream(await api("orders/" + o.order_id + "/events"), (x) => {
    if (monitor !== x.order_id) return;
    $("track").textContent =
      "Order " + x.order_id + " · " + x.status.replaceAll("_", " ");
    el(messages, "div", $("track").textContent, "trace");
    scrollEnd();
  });
}
async function send(s) {
  if (busy || !s.trim()) return;
  busy = true;
  $("send").disabled = true;
  $("message").value = "";
  $("intro").className = "compact";
  messages.querySelectorAll("button").forEach((x) => (x.disabled = true));
  el(messages, "div", s, "bubble user");
  scrollEnd();
  let reply;
  try {
    await stream(await api("chat", { text: s }), (e) => {
      if (e.tool)
        el(
          messages,
          "div",
          "↳ " + e.tool + " " + JSON.stringify(e.args),
          "trace",
        );
      if (e.cart) render(e.cart);
      if (e.order)
        watch(e.order).catch((err) => el(messages, "div", err.message));
      if (e.delta) {
        reply ??= el(messages, "div", "", "bubble");
        reply.textContent += e.delta;
      }
      if (["preview", "reconfirm"].includes(e.kind))
        for (const v of ["Yes", "No"])
          el(messages, "button", v, v === "Yes" ? "yes" : "").onclick = () =>
            send(v);
      scrollEnd();
    });
    if (speak && reply)
      speechSynthesis.speak(new SpeechSynthesisUtterance(reply.textContent));
    await refresh();
  } catch (e) {
    el(messages, "div", e.message, "bubble");
  } finally {
    busy = false;
    $("send").disabled = false;
    scrollEnd();
  }
}
$("chat").onsubmit = (e) => {
  e.preventDefault();
  send($("message").value);
};
document
  .querySelectorAll(".suggestions button")
  .forEach((b) => (b.onclick = () => send(b.textContent)));
$("preview").onclick = () => send("Preview");
$("clear").onclick = () => send("Clear cart");
$("sound").hidden = !window.speechSynthesis;
$("sound").onclick = () => {
  speak = !speak;
  $("sound").textContent = "Read aloud · " + (speak ? "On" : "Off");
};
const Voice = window.SpeechRecognition || window.webkitSpeechRecognition;
$("mic").hidden = !Voice;
$("mic").onclick = () => {
  const v = new Voice();
  v.lang = "en-IN";
  v.onresult = (e) => {
    $("message").value = e.results[0][0].transcript;
  };
  v.onerror = () =>
    el(messages, "p", "Voice unavailable. Type your request instead.");
  v.start();
};
async function boot() {
  if (!token)
    token = sessionStorage.token = (
      await api("eval/token", {
        city: "Bengaluru",
        diet: "veg",
        budget: 500,
        allergens: [],
      })
    ).token;
  await refresh();
}
boot().catch((e) => {
  if (e.message.includes("Bearer")) {
    sessionStorage.clear();
    location.reload();
  } else el(messages, "p", e.message);
});
