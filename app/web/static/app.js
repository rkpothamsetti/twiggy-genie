// The website. The server decides everything; this file only shows it.
// Text always goes in with textContent, never as HTML, so no menu or message can run as code.

const $ = (id) => document.getElementById(id);
const rupees = (amount) => `₹${amount.toLocaleString("en-IN")}`;

function make(tag, { text, className, ...rest } = {}, ...children) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  Object.assign(element, rest);
  element.append(...children.filter(Boolean));
  return element;
}

// ---------- talking to the server ----------

// Members have a cookie that scripts cannot read. Guests have a token for this tab only.
let guest = sessionStorage.getItem("twiggy_guest");

class Refused extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

async function send(method, path, body, signal) {
  const headers = {};
  if (guest) headers.Authorization = `Bearer ${guest}`;
  if (body) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, { method, headers, signal, body: body && JSON.stringify(body) });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Refused("OFFLINE", "Twiggy cannot be reached. Check your connection.");
  }
  if (!response.ok) {
    const { error } = await response.json().catch(() => ({}));
    if (response.status === 401 && profile) leave();
    throw new Refused(error?.code ?? "ERROR", error?.message ?? "Something went wrong.");
  }
  return response;
}

async function api(method, path, body) {
  const response = await send(method, path, body);
  return response.status === 204 ? null : response.json();
}

// Reads server-sent events. EventSource cannot send a guest's token, so we use fetch.
async function* events(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) return;
    waiting += value;
    const blocks = waiting.split("\n\n");
    waiting = blocks.pop();
    for (const block of blocks) {
      const kind = block.match(/^event: (.*)$/m)?.[1];
      const data = block.match(/^data: (.*)$/m)?.[1];
      if (kind && data) yield [kind, JSON.parse(data)];
    }
  }
}

// ---------- food rules, used by three forms ----------

for (const id of ["enter-profile", "profile-fields"]) {
  $(id).append($("profile-template").content.cloneNode(true));
}

function readProfile(form) {
  const data = new FormData(form);
  const others = data.get("other").split(",").map((word) => word.trim()).filter(Boolean);
  return {
    diet: data.get("diet"),
    city: data.get("city"),
    allergens: [...data.getAll("allergen"), ...others],
    budget: data.get("budget") ? Number(data.get("budget")) : null,
  };
}

function showProfile(form, profile) {
  form.diet.value = profile.diet;
  form.city.value = profile.city;
  for (const box of form.querySelectorAll("[name=allergen]")) {
    box.checked = profile.allergens.includes(box.value);
  }
  form.other.value = profile.unverified_allergens.join(", ").replaceAll("_", " ");
  form.budget.value = profile.budget ?? "";
  form.address.value = profile.address ?? "";
}

let profile = null;  // set while someone is signed in

// Runs a form's work once, with the button off, and shows any problem inside the form.
async function submit(form, work) {
  const problem = form.querySelector(".problem");
  const buttons = [...form.querySelectorAll("button:not(:disabled)")];
  problem.textContent = "";
  for (const button of buttons) button.disabled = true;
  try {
    await work();
  } catch (error) {
    problem.textContent = error.message;
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}

// ---------- coming in ----------

const TABS = {
  guest: ["See restaurants", "No account needed. This makes a test user for this browser tab."],
  signup: ["Create account", "Your orders and food rules are kept"],
  login: ["Log in", ""],
};
const FIRST_RULES = ["Save and see restaurants", "Twiggy checks every dish against these"];
let tab = "guest";

function chooseTab(name) {
  tab = name;
  const isNew = name === "google";  // back from Google for the first time
  $("rules-title").hidden = !isNew;
  $("tabs").hidden = isNew;
  $("google").hidden = isNew || !googleIsOn;
  for (const key of Object.keys(TABS)) {
    $(`tab-${key}`).setAttribute("aria-selected", key === name);
    $(`tab-${key}`).tabIndex = key === name ? 0 : -1;
  }
  const form = $("enter");
  form.setAttribute("aria-labelledby", `tab-${name}`);
  form.querySelector(".problem").textContent = "";
  const needsPassword = name === "signup" || name === "login";
  $("account-fields").hidden = !needsPassword;
  form.email.required = form.password.required = needsPassword;
  form.password.autocomplete = name === "signup" ? "new-password" : "current-password";
  form.password.minLength = name === "signup" ? 10 : 1;
  $("password-hint").hidden = name !== "signup";
  $("enter-profile").hidden = name === "login";
  [$("enter-button").textContent, $("enter-hint").textContent] = TABS[name] ?? FIRST_RULES;
}
let googleIsOn = false;

for (const [index, name] of Object.keys(TABS).entries()) {
  $(`tab-${name}`).addEventListener("click", () => chooseTab(name));
  $(`tab-${name}`).addEventListener("keydown", (event) => {
    const step = { ArrowRight: 1, ArrowLeft: 2 }[event.key];
    if (!step) return;
    const next = Object.keys(TABS)[(index + step) % 3];
    chooseTab(next);
    $(`tab-${next}`).focus();
  });
}

$("enter").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  submit(form, async () => {
    const [email, password] = [form.email.value.trim(), form.password.value];
    // Whoever used this tab before is gone, or their token would win over the new login.
    if (guest) forgetEverything();
    if (tab === "guest") {
      guest = (await api("POST", "/api/eval/token", readProfile(form))).token;
      sessionStorage.setItem("twiggy_guest", guest);
    } else if (tab === "signup") {
      await api("POST", "/api/auth/signup", { email, password, profile: readProfile(form) });
    } else if (tab === "google") {
      await api("POST", "/api/auth/google/profile", readProfile(form));
    } else {
      await api("POST", "/api/auth/login", { email, password });
    }
    form.password.value = "";
    await enter();
    go("restaurants");
  });
});

function forgetEverything() {
  stopFollowing();
  answering?.abort();
  clearInterval(groupTimer);
  sessionStorage.clear();
  guest = session = group = profile = null;
  $("group-card").hidden = $("order-card").hidden = true;
}

function leave() {
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  forgetEverything();
  chooseTab("guest");
  go("start");
}

// ---------- which page is open ----------

// The address says it (#restaurants, #menu/R012, #genie), so the browser's own Back works too.
const PROBLEMS = {
  "google-cancelled": "Google sign-in was cancelled",
  "google-failed": "Google sign-in did not work. Please try again.",
  "google-email-taken": "This email already has a Twiggy password. Log in with it below.",
};

function go(page) {
  if (location.hash === `#${page}`) showPage();
  else location.hash = page;
}

function showPage() {
  const [page, id] = location.hash.slice(1).split("/");
  const outside = !profile || (guest && (page === "start" || PROBLEMS[page]));
  $("welcome").hidden = !outside;
  $("app").hidden = $("menu").hidden = outside;
  $("back").hidden = outside || !guest;
  document.body.classList.toggle("inside", !outside);
  if (outside) {
    $("resume").hidden = !profile;
    if (page === "food-rules") chooseTab("google");
    else if (tab === "google") chooseTab("guest");
    if (PROBLEMS[page]) {
      if (page === "google-email-taken") chooseTab("login");
      $("enter").querySelector(".problem").textContent = PROBLEMS[page];
    }
    return;
  }
  const open = page === "genie" ? "chat" : page === "menu" && id ? "dishes" : "browse";
  for (const name of ["browse", "dishes", "chat"]) $(name).hidden = name !== open;
  for (const link of $("menu").querySelectorAll("a")) {
    if ((link.hash === "#genie") === (open === "chat")) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (open === "browse") findRestaurants();
  if (open === "dishes") openMenu(id);
  if (open === "chat") messages.scrollTop = messages.scrollHeight;
}
window.addEventListener("hashchange", () => {
  scrollTo(0, 0);
  $("app").scrollTop = 0;
  showPage();
});

$("log-out").addEventListener("click", async () => {
  await api("POST", "/api/auth/logout").catch(() => {});
  leave();
});

async function enter() {
  profile = await api("GET", "/api/profile");
  cuisines = null;
  for (const element of document.querySelectorAll(".members-only")) element.hidden = !!guest;
  showProfile($("profile-form"), profile);
  // A guest is a test user with fixed rules.
  for (const field of $("profile-form").querySelectorAll("input, select")) field.disabled = !!guest;
  $("save-profile").hidden = !!guest;
  await Promise.all([restoreChat(), loadCart(), loadGroup(), loadLatestOrder()]);
}

// ---------- restaurants and menus ----------

let cart = null;      // the last cart the server sent
let cuisines = null;  // of this city, from the first full list
let menu = null;      // the menu on screen
let searching = 0;

const minutes = (count) => `${count} min`;
const rated = (stars) => make("span", { className: "rating", text: `★ ${stars.toFixed(1)}` });

function restaurantCard(found) {
  return make("li", {},
    make("a", { className: "card restaurant", href: `#menu/${found.restaurant_id}` },
      make("h2", { text: found.name }),
      make("p", { className: "facts" }, rated(found.rating),
        make("span", { text: minutes(found.eta_minutes) }), make("span", { text: found.cuisine })),
      make("ul", { className: "lines" }, ...found.matching_dishes.slice(0, 2).map((dish) =>
        make("li", {}, mark(dish.veg_type), make("span", { text: dish.name }), make("span"),
          make("span", { className: "price", text: rupees(dish.price) }))))));
}

async function findRestaurants() {
  const mine = ++searching;
  $("browse-title").textContent = `Restaurants in ${profile.city}`;
  const wanted = new URLSearchParams({ limit: 20 });
  for (const [key, value] of new FormData($("filters"))) {
    if (value.trim()) wanted.set(key, value === "on" ? "true" : value.trim());
  }
  let result;
  try {
    result = await api("GET", `/api/restaurants?${wanted}`);
  } catch (error) {
    if (mine === searching) $("found").textContent = error.message;
    return;
  }
  if (mine !== searching) return;  // a newer search is on its way
  const { restaurants } = result;
  if (!cuisines && wanted.size === 1) {
    cuisines = [...new Set(restaurants.map((one) => one.cuisine))].sort();
    $("cuisine").replaceChildren(make("option", { value: "", text: "All cuisines" }),
      ...cuisines.map((text) => make("option", { text })));
  }
  $("found").textContent = restaurants.length
    ? `${restaurants.length} open now with food that fits your rules`
    : "Nothing open fits. Try another dish, or fewer filters.";
  $("restaurants").replaceChildren(...restaurants.map(restaurantCard));
}

let typing = null;
$("filters").addEventListener("input", (event) => {
  clearTimeout(typing);
  typing = setTimeout(findRestaurants, event.target.type === "search" ? 300 : 0);
});
$("filters").addEventListener("submit", (event) => {
  event.preventDefault();
  clearTimeout(typing);
  findRestaurants();
});

const SPICE = ["", "Mild", "A little spicy", "Spicy", "Very spicy", "Extremely spicy"];

function whyNot(dish) {
  if (dish.blocked_reason === "ALLERGEN_BLOCKED") {
    return `Contains ${dish.allergens.join(", ").replaceAll("_", " ")}`;
  }
  return dish.blocked_reason === "DIET_BLOCKED" ? "Does not fit the diet" : "Closed now";
}

function menuRow(dish) {
  const inCart = cart?.items.find((item) => item.dish_id === dish.dish_id);
  const facts = [SPICE[dish.spice_level], dish.orderable ? null : whyNot(dish)].filter(Boolean);
  return make("li", { className: dish.orderable ? "" : "blocked" },
    mark(dish.veg_type),
    make("div", {},
      make("h3", { text: dish.name }),
      make("p", { className: "facts" }, rated(dish.rating),
        ...facts.map((text) => make("span", { text })))),
    make("span", { className: "price", text: rupees(dish.price) }),
    inCart ? stepper(inCart)
      : dish.orderable
        ? make("button", { type: "button", className: "add", text: "Add", ariaLabel: `Add ${dish.name}`, onclick: () => addDish(dish) })
        : make("span"));
}

const backToList = () => make("a", { className: "back", href: "#restaurants" },
  $("back").querySelector("svg").cloneNode(true), "All restaurants");

function showMenu() {
  if (!menu || $("dishes").hidden) return;
  const { restaurant, dishes } = menu;
  const good = dishes.filter((dish) => dish.orderable);
  const rest = dishes.filter((dish) => !dish.orderable);
  const list = (some) => make("ul", { className: "menu-list" }, ...some.map(menuRow));
  $("dishes").replaceChildren(...[
    backToList(),
    make("h1", { text: restaurant.name }),
    make("p", { className: "facts" }, rated(restaurant.rating),
      make("span", { text: restaurant.cuisine }),
      make("span", { text: restaurant.is_open ? "Open now" : "Closed now" })),
    good.length > 0 && list(good),
    rest.length > 0 && restaurant.is_open && make("h2", { text: "Not for you" }),
    rest.length > 0 && list(rest),
  ].filter(Boolean));
}

async function openMenu(id) {
  if (menu?.restaurant.restaurant_id !== id) {
    menu = null;
    $("dishes").replaceChildren(make("p", { className: "hint", text: "Opening the menu" }));
  }
  try {
    const answer = await api("GET", `/api/restaurants/${encodeURIComponent(id)}/menu`);
    if (location.hash !== `#menu/${id}`) return;
    menu = answer;
    showMenu();
  } catch (error) {
    if (location.hash !== `#menu/${id}`) return;
    $("dishes").replaceChildren(
      backToList(),
      make("p", { className: "problem", text: error.code === "OFFLINE" ? error.message : "This menu could not be opened" }));
  }
}

async function addDish(dish, replace_cart = false) {
  retirePreviews();
  try {
    showCart(await api("PUT", `/api/cart/items/${dish.dish_id}`, { quantity: 1, mode: "set", replace_cart }));
  } catch (error) {
    if (error.code !== "CART_RESTAURANT_CONFLICT") {
      cartProblem(error.message);
      return;
    }
    $("replace-text").textContent = `One order comes from one restaurant. Your cart has food from ${cart?.restaurant_name ?? "another one"}.`;
    $("replace").onclick = () => {
      $("replace-dialog").close();
      addDish(dish, true);
    };
    $("replace-dialog").showModal();
  }
}

// ---------- placing an order without Genie ----------

// Same two steps as with Genie: the server makes a preview, and only its id can place the order.
function reviewTicket(title, children, yes, id) {
  const problem = make("p", { className: "problem", role: "alert" });
  const place = make("button", { type: "button", className: "primary", text: yes, onclick: () => placeOrder(id, place, problem) });
  $("review-dialog").replaceChildren(make("div", { className: "ticket" },
    make("h2", { text: title }), ...children, problem,
    make("div", { className: "row" },
      make("button", { type: "button", text: "Not yet", onclick: () => $("review-dialog").close() }), place)));
}

async function review() {
  retirePreviews();
  try {
    const preview = await api("POST", "/api/orders/preview", {});
    reviewTicket(preview.cart.restaurant_name, slip(preview), "Place order", preview.confirmation_id);
    $("review-dialog").showModal();
  } catch (error) {
    cartProblem(error.message);
  }
}

async function placeOrder(confirmation_id, button, problem) {
  button.disabled = true;
  problem.textContent = "";
  try {
    const answer = await api("POST", "/api/orders", { confirmation_id });
    if (answer.result === "needs_second_confirmation") {
      reviewTicket("Please confirm once more",
        answer.reasons.map((text) => make("p", { className: "warning", text })),
        "Yes, I am sure", answer.second_confirmation_id);
      return;
    }
    $("review-dialog").close();
    showCart(null);
    loadGroup();
    follow(answer.order);
    $("order-card").scrollIntoView({ block: "nearest" });
  } catch (error) {
    problem.textContent = error.message;
    button.disabled = false;
  }
}

// ---------- the chat ----------

let session = sessionStorage.getItem("twiggy_chat");
let answering = null;
const messages = $("messages");

function add(element) {
  const nearEnd = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 160;
  messages.append(element);
  if (nearEnd) messages.scrollTop = messages.scrollHeight;
  return element;
}

const bubble = (who, text = "") => add(make("div", { className: `bubble ${who}`, text }));
const note = (text, bad = false) => add(make("p", { className: bad ? "note bad" : "note", text }));

const IDEAS = [
  "Something spicy under ₹300",
  "What suits the weather today?",
  "A light lunch, nothing fried",
  "Mujhe meetha chahiye, 200 ke andar",
];

function showEmptyChat() {
  const chips = IDEAS.map((text) =>
    make("button", { type: "button", text, onclick: () => say(text) }));
  messages.replaceChildren(make("div", { className: "empty-chat" },
    make("h2", { text: "What would you like to eat?" }),
    make("div", { className: "chips" }, ...chips)));
}

async function restoreChat() {
  showEmptyChat();
  if (!session) return;
  try {
    const lines = await api("GET", `/api/chat/${session}`);
    if (!lines.length) return;
    messages.replaceChildren();
    for (const { role, text } of lines) bubble(role === "user" ? "user" : "genie", text);
    messages.scrollTop = messages.scrollHeight;
  } catch {
    forgetChat();
  }
}

function forgetChat() {
  session = null;
  sessionStorage.removeItem("twiggy_chat");
}

$("new-chat").addEventListener("click", () => {
  answering?.abort();
  forgetChat();
  showEmptyChat();
  $("message").focus();
});

const TOOLS = {
  search_restaurants: "Searched restaurants",
  get_menu: "Read a menu",
  add_to_cart: "Changed the cart",
  view_cart: "Looked at the cart",
  preview_order: "Prepared a preview",
  place_order: "Tried to place the order",
  track_order: "Checked the order",
  cancel_order: "Cancelled the order",
};

function showTool(trace, { name, input, outcome }) {
  const blocked = outcome !== "ok";
  const inputs = Object.entries(input).map(([key, value]) => `${key}: ${JSON.stringify(value)}`);
  trace.list.append(make("li", {},
    `${TOOLS[name] ?? name} `,
    blocked && make("span", { className: "blocked", text: outcome }),
    inputs.length > 0 && make("code", { text: ` ${inputs.join(", ")}` })));
  const count = trace.list.children.length;
  trace.summary.textContent = `Genie used ${count} tool${count === 1 ? "" : "s"}`;
}

function newTrace() {
  const summary = make("summary");
  const list = make("ol");
  add(make("details", { className: "trace" }, summary, list));
  return { summary, list };
}

function retirePreviews() {
  for (const ticket of messages.querySelectorAll(".ticket:not(.old)")) {
    ticket.classList.add("old");
    ticket.querySelector(".row")?.remove();
  }
}

// The square mark that Indian menus put beside every dish.
const MARKS = { veg: "Veg", egg: "Contains egg", nonveg: "Non-veg" };
const mark = (kind) => make("span", {
  className: `mark ${kind}`, role: "img", ariaLabel: MARKS[kind], title: MARKS[kind],
});

function dishLines(items) {
  return make("ul", { className: "lines" }, ...items.map((item) => make("li", {},
    mark(item.veg_type),
    make("span", { text: `${item.quantity} × ${item.name}` }),
    make("span"),
    make("span", { className: "price", text: rupees(item.unit_price * item.quantity) }))));
}

const totalLine = (amount) => make("p", { className: "total" },
  make("span", { text: "Total" }), make("span", { text: rupees(amount) }));

function answerButtons(yes) {
  return make("div", { className: "row" },
    make("button", { type: "button", text: "Not yet", onclick: retirePreviews }),
    // The same path as typing it: the server checks this yes against the preview.
    make("button", { type: "button", className: "primary", text: yes, onclick: () => say("Yes") }));
}

const slip = (preview) => [
  dishLines(preview.cart.items),
  totalLine(preview.cart.total),
  make("p", { className: "hint", text: `About ${preview.eta_minutes} min to ${preview.address}` }),
  ...preview.warnings.map((text) => make("p", { className: "warning", text })),
];

function showPreview(preview) {
  retirePreviews();
  add(make("div", { className: "ticket" },
    make("h2", { text: preview.cart.restaurant_name }),
    ...slip(preview),
    answerButtons("Place order")));
}

function showAskAgain({ reasons }) {
  retirePreviews();
  add(make("div", { className: "ticket" },
    make("h2", { text: "Please confirm once more" }),
    ...reasons.map((text) => make("p", { className: "warning", text })),
    answerButtons("Yes, I am sure")));
}

async function say(text) {
  text = text.trim();
  if (!text || answering) return;
  messages.querySelector(".empty-chat")?.remove();
  retirePreviews();
  stopSpeaking();
  bubble("user", text);
  messages.scrollTop = messages.scrollHeight;
  const thinking = add(make("p", { className: "note thinking", text: "Genie is thinking" }));
  const me = answering = new AbortController();
  $("send").disabled = true;
  let current = null, trace = null, spoken = "";
  const later = [];  // tickets go below Genie's words
  try {
    const response = await send("POST", "/api/chat", { message: text, session_id: session }, me.signal);
    for await (const [kind, data] of events(response)) {
      if (kind === "session") {
        session = data.session_id;
        sessionStorage.setItem("twiggy_chat", session);
      } else if (kind === "text") {
        current ??= bubble("genie");
        current.textContent += data.text;
        spoken += data.text;
        add(thinking);
      } else if (kind === "tool") {
        trace ??= newTrace();
        showTool(trace, data);
        current = null;
        spoken += " ";
        add(thinking);
      } else if (kind === "cart") {
        showCart(data);
        later.length = 0;  // a preview from before this change is worthless
      } else if (kind === "preview") {
        later.push(() => showPreview(data));
      } else if (kind === "ask_again") {
        later.push(() => showAskAgain(data));
      } else if (kind === "order") {
        showCart(null);
        loadGroup();
        follow(data);
      } else if (kind === "error") {
        note(data.message, true);
        later.length = 0;
      }
    }
    for (const show of later) show();
    if (spoken.trim()) speak(spoken);
  } catch (error) {
    if (error.name !== "AbortError") note(error instanceof Refused ? error.message : "The connection broke. Please try again.", true);
  } finally {
    thinking.remove();
    if (answering === me) {
      answering = null;
      $("send").disabled = false;
    }
    if (profile) loadCart();
  }
}

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  if (answering) return;
  say($("message").value);
  $("message").value = "";
  fitBox();
});

function fitBox() {
  $("message").style.height = "auto";
  $("message").style.height = `${$("message").scrollHeight + 2}px`;
}
$("message").addEventListener("input", fitBox);
$("message").addEventListener("keydown", (event) => {
  // While a Hindi keyboard is composing a letter, Enter belongs to the keyboard.
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
});

// ---------- the cart ----------

function stepper(item) {
  const step = (quantity, label, text) => make("button", {
    type: "button", text, ariaLabel: `${label} ${item.name}`,
    onclick: () => setQuantity(item.dish_id, quantity),
  });
  return make("div", { className: "stepper" },
    step(item.quantity - 1, "One less", "−"),
    make("output", { text: item.quantity }),
    step(item.quantity + 1, "One more", "+"));
}

// Said in the cart, because the chat may be hidden.
const cartProblem = (text) => {
  $("cart").querySelector(".problem")?.remove();
  $("cart").append(make("p", { className: "problem", role: "alert", text }));
  $("cart").scrollIntoView({ block: "nearest" });
};

function showCart(now) {
  cart = now;
  showMenu();
  const count = cart?.items.reduce((sum, item) => sum + item.quantity, 0) ?? 0;
  $("cart-bar").hidden = !count;
  if (count) $("cart-bar").firstChild.textContent = `${count} ${count === 1 ? "dish" : "dishes"}, ${rupees(cart.total)}`;
  if (!cart?.items.length) {
    $("cart").replaceChildren(make("p", { className: "hint", text: "Empty. Add dishes from a menu, or ask Genie." }));
    return;
  }
  const lines = cart.items.map((item) => make("li", {},
    mark(item.veg_type),
    make("span", { text: item.name }),
    stepper(item),
    make("span", { className: "price", text: rupees(item.line_total) })));
  const mayOrder = !group || group.you_are_host;
  $("cart").replaceChildren(
    make("p", { className: "hint", text: `${cart.restaurant_name}, about ${cart.eta_minutes} min` }),
    make("ul", { className: "lines" }, ...lines),
    totalLine(cart.total),
    ...cart.warnings.map((text) => make("p", { className: "warning", text })),
    mayOrder
      ? make("button", { type: "button", className: "primary", text: "Review order", onclick: review })
      : make("p", { className: "hint", text: "The person who started the group places the order" }));
}

$("cart-bar").addEventListener("click", () => $("cart-title").scrollIntoView({ block: "start" }));

async function loadCart() {
  try {
    showCart(await api("GET", "/api/cart"));
  } catch { /* the cart on screen stays */ }
}

async function setQuantity(dishId, quantity) {
  // The old preview no longer matches the cart, and the server would refuse it anyway.
  retirePreviews();
  try {
    showCart(await api("PUT", `/api/cart/items/${dishId}`, { quantity, mode: "set" }));
  } catch (error) {
    await loadCart();
    cartProblem(error.message);
  }
}

// ---------- live tracking ----------

const STEPS = {
  PLACED: "Order placed",
  ACCEPTED: "Restaurant accepted",
  PREPARING: "Being cooked",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};
const isOver = (order) => ["DELIVERED", "CANCELLED"].includes(order.status);
let following = null;

function stopFollowing() {
  following?.abort();
  following = null;
}

function showOrder(order) {
  $("order-card").hidden = false;
  const now = order.timeline.findIndex((step) => step.status === order.status);
  const steps = order.timeline.map(({ status }, index) => make("li", {
    className: index < now || (index === now && isOver(order)) ? "done" : index === now ? "done now" : "",
    text: STEPS[status],
  }));
  if (now >= 0) steps[now].setAttribute("aria-current", "step");
  const canCancel = ["PLACED", "ACCEPTED"].includes(order.status);
  $("order").replaceChildren(
    make("p", { className: "hint", text: `${order.restaurant_name}, ${rupees(order.total)}` }),
    dishLines(order.items),
    make("ol", { className: "steps" }, ...steps),
    canCancel && make("button", { type: "button", text: "Cancel order", onclick: () => cancel(order) }) || "");
}

async function cancel(order) {
  try {
    showOrder(await api("POST", `/api/orders/${order.order_id}/cancel`));
  } catch (error) {
    $("order").append(make("p", { className: "problem", role: "alert", text: error.message }));
  }
}

// Every change is pushed by the server, shown on the right and announced in the chat.
async function follow(order) {
  stopFollowing();
  const me = following = new AbortController();
  let last = order.status;
  showOrder(order);
  while (!me.signal.aborted && !isOver(order)) {
    try {
      const response = await send("GET", `/api/orders/${order.order_id}/live`, null, me.signal);
      for await (const [, now] of events(response)) {
        order = now;
        showOrder(order);
        if (order.status !== last) note(`${order.restaurant_name}: ${STEPS[order.status].toLowerCase()}`);
        last = order.status;
      }
    } catch (error) {
      if (error.name === "AbortError" || ["NOT_FOUND", "UNAUTHENTICATED"].includes(error.code)) return;
    }
    if (!isOver(order)) await new Promise((resolve) => setTimeout(resolve, 3000));
  }
}

async function loadLatestOrder() {
  $("order-card").hidden = true;
  const [latest] = await api("GET", "/api/orders").catch(() => []);
  if (latest && !isOver(latest)) follow(latest);
}

// ---------- dialogs ----------

for (const button of document.querySelectorAll("[data-open]")) {
  button.addEventListener("click", () => {
    if (button.dataset.open === "connect-dialog") loadTokens();
    $(button.dataset.open).showModal();
  });
}
for (const button of document.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => button.closest("dialog").close());
}

$("profile-form").addEventListener("submit", (event) => {
  event.preventDefault();
  submit(event.target, async () => {
    const wanted = { ...readProfile(event.target), address: event.target.address.value.trim() || null };
    if (profile.city !== wanted.city) cuisines = null;
    profile = await api("PUT", "/api/profile", wanted);
    showProfile(event.target, profile);
    $("profile-dialog").close();
    retirePreviews();
    note("Your food rules are saved");
    await loadCart();
    showPage();
  });
});

let group = null;
let groupTimer = null;

async function loadGroup() {
  try {
    showGroup(await api("GET", "/api/group"));
  } catch { /* try again at the next tick */ }
}

function showGroup(now) {
  const ended = group && !now;
  group = now;
  clearInterval(groupTimer);
  $("group-card").hidden = !group;
  if (ended) note("The group order has ended");
  if (!group) return;
  // Friends change the same cart, so look regularly.
  groupTimer = setInterval(() => { if (!document.hidden) { loadGroup(); loadCart(); } }, 5000);
  const rules = [...group.diets, ...group.allergens.map((word) => `no ${word.replaceAll("_", " ")}`)];
  $("group-card").replaceChildren(
    make("h2", { text: `Group order, ${group.people} ${group.people === 1 ? "person" : "people"}` }),
    make("p", { className: "group-code", text: group.code }),
    make("p", { className: "hint", text: "Friends join with this code" }),
    make("p", { className: "hint", text: `Every dish must fit: ${rules.join(", ")}` }),
    make("button", { type: "button", text: group.you_are_host ? "Close the group" : "Leave the group", onclick: leaveGroup }));
}

async function leaveGroup() {
  try {
    await api("DELETE", "/api/group");
  } catch (error) {
    note(error.message, true);
  }
  await loadGroup();
  loadCart();
}

const enterGroup = (request) => submit($("group-form"), async () => {
  showGroup(await request());
  $("group-dialog").close();
  $("group-form").reset();
  retirePreviews();
  loadCart();
});
$("start-group").addEventListener("click", () => enterGroup(() => api("POST", "/api/group")));
$("group-form").addEventListener("submit", (event) => {
  event.preventDefault();
  enterGroup(() => api("POST", "/api/group/join", { code: event.target.code.value.trim() }));
});

$("mcp-address").textContent = `${location.origin}/mcp`;

async function loadTokens() {
  const tokens = await api("GET", "/api/tokens").catch(() => []);
  $("tokens").replaceChildren(...tokens.map(({ id, created_at }) => make("li", { className: "row" },
    make("span", { text: `Token from ${new Date(created_at).toLocaleString()}` }),
    make("button", { type: "button", text: "Revoke", onclick: async () => {
      await api("DELETE", `/api/tokens/${id}`).catch(() => {});
      loadTokens();
    } }))));
}

$("make-token").addEventListener("click", () => submit($("connect-dialog"), async () => {
  const { token } = await api("POST", "/api/tokens");
  $("new-token").hidden = false;
  $("new-token").querySelector("code").textContent = token;
  loadTokens();
}));
$("connect-dialog").addEventListener("close", () => {
  $("new-token").hidden = true;
  $("new-token").querySelector("code").textContent = "";
});

// ---------- voice ----------

const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
let listening = null;

function stopSpeaking() {
  window.speechSynthesis?.cancel();
}

function speak(text) {
  if (!$("speak").checked || !window.speechSynthesis) return;
  const words = new SpeechSynthesisUtterance(text.replaceAll("₹", "rupees "));
  // Read Hindi letters with a Hindi voice, whatever the menu says.
  words.lang = /[\u0900-\u097f]/.test(text) ? "hi-IN" : $("voice-language").value;
  speechSynthesis.speak(words);
}

$("speak").addEventListener("change", stopSpeaking);

if (Recognition) {
  $("mic").hidden = false;
  $("mic").addEventListener("click", () => {
    if (listening) {
      listening.stop();
      return;
    }
    stopSpeaking();
    listening = new Recognition();
    listening.lang = $("voice-language").value;
    listening.interimResults = true;
    $("mic").setAttribute("aria-pressed", "true");
    listening.onresult = ({ results }) => {
      $("message").value = [...results].map((result) => result[0].transcript).join("");
      fitBox();
    };
    listening.onerror = ({ error }) => {
      if (error === "not-allowed") note("Allow the microphone in your browser to speak.", true);
      else if (error !== "aborted" && error !== "no-speech") note("Voice did not work. Please type.", true);
    };
    // The words wait in the box, so a misheard order is never sent by itself.
    listening.onend = () => {
      listening = null;
      $("mic").setAttribute("aria-pressed", "false");
      $("message").focus();
    };
    listening.start();
  });
}

// ---------- start ----------

chooseTab("guest");
api("GET", "/api/auth/options").then(({ google }) => {
  googleIsOn = google;
  $("google").hidden = !google || tab === "google";
}).catch(() => {});
// Back from Google. A test user left in this tab must not hide the person who just logged in.
if (["#signed-in", "#food-rules"].includes(location.hash)) forgetEverything();
try {
  await enter();
  if (["", "#signed-in", "#food-rules"].includes(location.hash)) history.replaceState(null, "", "#restaurants");
} catch (error) {
  if (error.code === "UNAUTHENTICATED") forgetEverything();
}
showPage();
