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
  $("jumpCart").textContent = c.items.length
    ? "View cart  ·  " + $("count").textContent + "  ·  ₹" + c.total + "  ↓"
    : "View cart & group orders  ↓";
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
    sessionStorage.removeItem("group");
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
  $("voiceState").textContent = "";
  $("intro").className = "compact";
  messages.querySelectorAll("button").forEach((x) => (x.disabled = true));
  el(messages, "div", s, "bubble user");
  scrollEnd();
  let reply, trace, summary, options, heading;
  let spoken = "";
  let calls = 0;
  const showTrace = (label, detail) => {
    if (!trace) {
      trace = el(messages, "details", "", "tools");
      summary = el(trace, "summary", "");
      trace.ontoggle = () => {
        if (trace.open) trace.scrollIntoView({ block: "nearest" });
      };
    }
    summary.textContent = "Tool activity (" + ++calls + ")";
    const row = el(trace, "div", "", "trace");
    el(row, "b", label);
    if (detail) el(row, "div", detail);
  };
  try {
    await stream(await api("chat", { text: s }), (e) => {
      if (e.tool)
        showTrace(
          e.tool,
          Object.keys(e.args || {}).length ? JSON.stringify(e.args) : "",
        );
      if (e.model || e.fallback)
        showTrace(e.fallback || "Search assistance", e.model);
      if (e.options) {
        options = e.options;
        heading = e.heading;
      }
      if (e.choices) {
        const list = el(messages, "div", "", "options");
        for (let i = 1; i <= e.choices; i++) {
          const item = options?.[i - 1];
          const button = el(list, "button", "");
          if (item) {
            el(button, "b", i + ". " + item.quantity + " × " + item.name);
            el(button, "strong", "₹" + item.total);
            el(
              button,
              "span",
              item.restaurant + " · " + item.eta_minutes + " min",
            );
            el(
              button,
              "span",
              "Listed allergens · " + (item.allergens.join(", ") || "None"),
            );
          } else button.textContent = "Choose " + i;
          button.onclick = () => send(String(i));
        }
      }
      if (e.kind === "placed") resetHost();
      if (e.cart) render(e.cart);
      if (e.order)
        watch(e.order).catch((err) => el(messages, "div", err.message));
      if (e.delta) {
        reply ??= el(messages, "div", "", "bubble");
        spoken += e.delta;
        reply.textContent = heading
          ? heading + ". Choose a dish below."
          : spoken;
      }
      if (["preview", "reconfirm"].includes(e.kind))
        for (const v of ["Yes", "No"])
          el(messages, "button", v, v === "Yes" ? "yes" : "").onclick = () =>
            send(v);
      scrollEnd();
    });
    if (speak && reply) {
      const utterance = new SpeechSynthesisUtterance(spoken);
      utterance.lang = $("language").value;
      speechSynthesis.speak(utterance);
    }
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
$("jumpCart").onclick = () => {
  $("cart").focus({ preventScroll: true });
  $("cart").scrollIntoView({ block: "start" });
};
function backToChat() {
  if (matchMedia("(max-width: 760px)").matches) {
    $("conversation").scrollIntoView({ block: "start" });
    $("message").focus({ preventScroll: true });
  }
}
$("backChat").onclick = backToChat;
$("preview").onclick = () => {
  backToChat();
  send("Preview");
};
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
  v.lang = $("language").value;
  v.onstart = () => {
    $("voiceState").textContent = "Listening…";
    $("mic").disabled = true;
  };
  v.onend = () => {
    $("mic").disabled = false;
    if ($("voiceState").textContent === "Listening…")
      $("voiceState").textContent = "";
  };
  v.onresult = (e) => {
    $("message").value = e.results[0][0].transcript;
    $("voiceState").textContent = "Review your words and press Send.";
    $("message").focus();
  };
  v.onerror = () =>
    el(messages, "p", "Voice unavailable. Type your request instead.");
  v.start();
};
async function boot() {
  if (!token)
    token = sessionStorage.token = (
      await api("eval/token", {
        city: groupCity || "Bengaluru",
        diet: "veg",
        budget: 500,
        allergens: [],
      })
    ).token;
  await refresh();
}
const params = new URLSearchParams(location.hash.slice(1));
const guestCode = params.get("join");
const groupCity = [
  "Bengaluru",
  "Delhi",
  "Pune",
  "Mumbai",
  "Chennai",
  "Hyderabad",
].find((x) => x === params.get("city"));
let timer;
function resetHost() {
  clearInterval(timer);
  $("host").hidden = true;
  $("link").value = "";
  $("invite").hidden = !!guestCode;
  sessionStorage.removeItem("group");
}
function showHost(link, expires) {
  resetHost();
  if (expires <= Date.now()) return;
  sessionStorage.group = JSON.stringify({ link, expires });
  $("link").value = link;
  $("host").hidden = false;
  $("invite").hidden = true;
  timer = setInterval(async () => {
    if (expires <= Date.now()) return resetHost();
    if (!busy && !document.hidden)
      try {
        render(await api("tools/view_cart", {}));
      } catch {
        resetHost();
      }
  }, 5000);
}
function notice(e) {
  $("notice").textContent = e.message || e;
}
$("invite").onclick = async () => {
  try {
    let r = await api("group", {});
    showHost(
      location.origin + "/#join=" + r.code + "&city=" + r.city,
      Date.now() + 1800000,
    );
  } catch (e) {
    notice(e);
  }
};
$("copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("link").value);
    notice("Link copied");
  } catch {
    $("link").select();
    notice("Copy the selected link");
  }
};
$("stop").onclick = async () => {
  try {
    await api("group", undefined, "DELETE");
    resetHost();
    notice("Link closed");
  } catch (e) {
    notice(e);
  }
};
$("leave").onclick = () => location.assign(location.pathname + "?personal=1");
$("lookup").onsubmit = async (e) => {
  e.preventDefault();
  const list = $("matches");
  list.replaceChildren();
  try {
    const r = await api("tools/search_restaurants", {
      query: $("term").value.trim(),
    });
    for (const place of r.restaurants)
      for (const dish of place.dishes) {
        if (list.children.length >= 10) break;
        const b = el(
          list,
          "button",
          "+ " + dish.name + " · ₹" + dish.price + " · " + place.name,
        );
        b.onclick = async () => {
          b.disabled = true;
          try {
            await api("group/add", {
              code: guestCode,
              dish_id: dish.id,
              quantity: 1,
            });
            notice("Added " + dish.name + " to the group cart");
          } catch (e) {
            notice(e);
          } finally {
            b.disabled = false;
          }
        };
      }
    if (!list.children.length) notice("No matching dishes.");
  } catch (e) {
    notice(e);
  }
};
if (guestCode) {
  $("guest").hidden = false;
  $("invite").hidden = true;
  $("groupcity").textContent = "Group order · " + (groupCity || "Check link");
  document.body.classList.add("joining");
} else if (sessionStorage.group) {
  const g = JSON.parse(sessionStorage.group);
  showHost(g.link, g.expires);
}
boot().catch((e) => {
  if (e.message.includes("Bearer")) {
    sessionStorage.clear();
    sessionStorage.removeItem("group");
    location.reload();
  } else el(messages, "p", e.message);
});
