(() => {
  "use strict";

  const GRAPHQL = "/graphql";
  const $ = (id) => document.getElementById(id);
  let token = sessionStorage.getItem("token");
  let viewer = null;
  let accounts = [];
  let dailyChart = null;
  let accountsChart = null;

  // Protección contra respuestas fuera de orden.
  let requestId = 0;
  let controller = null;

  async function gql(query, variables, signal) {
    const headers = { "Content-Type": "application/json" };
    if (token) headers["Authorization"] = "Bearer " + token;
    const res = await fetch(GRAPHQL, {
      method: "POST",
      headers,
      body: JSON.stringify({ query, variables }),
      signal,
    });
    const body = await res.json();
    if (body.errors && body.errors.length) {
      const err = new Error(body.errors[0].message);
      err.graphql = true;
      throw err;
    }
    return body.data;
  }

  const fmt = (s) => Number(s).toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function show(loggedIn) {
    $("login-view").classList.toggle("hidden", loggedIn);
    $("app-view").classList.toggle("hidden", !loggedIn);
  }

  function logout() {
    if (controller) controller.abort();
    requestId++;
    token = null;
    viewer = null;
    sessionStorage.removeItem("token");
    show(false);
  }

  // ---------------------------------------------------------------- login
  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("login-error").textContent = "";
    try {
      const data = await gql(
        "mutation($e:String!,$p:String!){ login(email:$e,password:$p){ token } }",
        { e: $("email").value, p: $("password").value }
      );
      token = data.login.token;
      sessionStorage.setItem("token", token);
      await init();
    } catch (err) {
      $("login-error").textContent = err.message;
    }
  });
  $("logout").addEventListener("click", logout);

  async function init() {
    try {
      const data = await gql(
        "{ viewer { name email role company { name } permissions } accounts { id name } }"
      );
      viewer = data.viewer;
      accounts = data.accounts;
    } catch (err) {
      logout();
      $("login-error").textContent = err.message;
      return;
    }
    show(true);
    $("user-info").textContent =
      `${viewer.name} (${viewer.email}) · Empresa ${viewer.company.name} · ${viewer.role}`;
    $("account").innerHTML = accounts.map((a) => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join("");
    $("tx-section").classList.toggle("hidden", !viewer.permissions.includes("transactions.write"));
    refresh();
  }

  // ------------------------------------------------------------- consulta
  const SERIES_Q = `query($id:ID!,$f:Date!,$t:Date!){
    accountFinancialSeries(accountId:$id, fromDate:$f, toDate:$t){
      accountName openingBalance closingBalance totalIncome totalExpense
      days { date income expense net balance }
    }}`;

  async function refresh() {
    if (!viewer) return;
    if (controller) controller.abort();
    controller = new AbortController();
    const myId = ++requestId;
    const signal = controller.signal;

    const accountId = $("account").value;
    const from = $("from-date").value;
    const to = $("to-date").value;
    $("status").textContent = "";
    if (!accountId || !from || !to) return;

    try {
      const [selected, ...all] = await Promise.all([
        gql(SERIES_Q, { id: accountId, f: from, t: to }, signal),
        ...accounts.map((a) => gql(SERIES_Q, { id: a.id, f: from, t: to }, signal)),
      ]);
      if (myId !== requestId) return; // respuesta obsoleta
      renderSelected(selected.accountFinancialSeries);
      renderAccounts(all.map((d) => d.accountFinancialSeries));
    } catch (err) {
      if (err.name === "AbortError" || myId !== requestId) return;
      $("status").textContent = err.message;
    }
  }

  function renderSelected(s) {
    $("k-opening").textContent = fmt(s.openingBalance);
    $("k-income").textContent = fmt(s.totalIncome);
    $("k-expense").textContent = fmt(s.totalExpense);
    $("k-closing").textContent = fmt(s.closingBalance);

    $("table-body").innerHTML = s.days
      .map(
        (d) => `<tr><td>${esc(d.date)}</td><td>${fmt(d.income)}</td><td>${fmt(d.expense)}</td>
        <td class="${d.net.startsWith("-") ? "neg" : ""}">${fmt(d.net)}</td>
        <td class="${d.balance.startsWith("-") ? "neg" : ""}">${fmt(d.balance)}</td></tr>`
      )
      .join("");

    if (dailyChart) dailyChart.destroy();
    dailyChart = new Chart($("chart-daily"), {
      data: {
        labels: s.days.map((d) => d.date),
        datasets: [
          { type: "bar", label: "Ingresos", data: s.days.map((d) => Number(d.income)), backgroundColor: "#27ae60" },
          { type: "bar", label: "Egresos", data: s.days.map((d) => -Number(d.expense)), backgroundColor: "#c0392b" },
          { type: "line", label: "Saldo", data: s.days.map((d) => Number(d.balance)), borderColor: "#2b59c3", tension: 0.2 },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false, animation: false },
    });
  }

  function renderAccounts(list) {
    if (accountsChart) accountsChart.destroy();
    accountsChart = new Chart($("chart-accounts"), {
      type: "bar",
      data: {
        labels: list.map((s) => s.accountName),
        datasets: [{
          label: "Saldo final",
          data: list.map((s) => Number(s.closingBalance)),
          backgroundColor: list.map((s) => (s.closingBalance.startsWith("-") ? "#c0392b" : "#2b59c3")),
        }],
      },
      options: { responsive: true, maintainAspectRatio: false, animation: false },
    });
  }

  ["account", "from-date", "to-date"].forEach((id) => $(id).addEventListener("change", refresh));

  // ------------------------------------------------------ crear movimiento
  $("tx-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const msg = $("tx-msg");
    msg.className = "";
    msg.textContent = "";
    const key = (crypto.randomUUID && crypto.randomUUID()) || String(Date.now()) + Math.random();
    try {
      const data = await gql(
        `mutation($a:ID!,$d:Date!,$t:String!,$m:String!,$k:String!){
          createTransaction(accountId:$a,date:$d,type:$t,amount:$m,idempotencyKey:$k){ id amount }}`,
        { a: $("account").value, d: $("tx-date").value, t: $("tx-type").value, m: $("tx-amount").value.trim(), k: key }
      );
      msg.className = "ok";
      msg.textContent = `Movimiento #${data.createTransaction.id} registrado por ${data.createTransaction.amount}`;
      $("tx-amount").value = "";
      refresh();
    } catch (err) {
      msg.className = "err";
      msg.textContent = err.message;
    }
  });

  if (token) init(); else show(false);
})();
