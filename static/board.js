(() => {
  const STORAGE_KEY = "footballAttendance.mePersonId";
  const $ = (selector) => document.querySelector(selector);
  const board = $("[data-board]");
  const pitch = $("[data-pitch]");
  const track = $("[data-track]");
  const ball = $("[data-ball]");
  const filter = $("#name-filter");
  const keeperLabel = $("[data-keeper]");
  const keeperBox = keeperLabel.querySelector("input");
  let state = JSON.parse($("#board-state").textContent);
  let saving = false;

  // --- who is using this phone -------------------------------------------------

  let meId = null;
  try { meId = localStorage.getItem(STORAGE_KEY); } catch {}

  const setMe = (id) => {
    meId = id;
    try {
      if (id) localStorage.setItem(STORAGE_KEY, id);
      else localStorage.removeItem(STORAGE_KEY);
    } catch {}
    render();
  };

  const findMe = () => state.people.find((p) => String(p.id) === meId);
  const firstName = (person) => person.name.trim().split(/\s+/)[0];
  const initials = (person) => {
    const words = person.name.trim().split(/\s+/);
    return (words[0][0] + (words.length > 1 ? words[words.length - 1][0] : "")).toUpperCase();
  };

  // --- the pitch ---------------------------------------------------------------

  const onPitch = new Set(); // people already drawn, so only new ones drop in

  const placePlayers = () => {
    const max = state.max_players;
    const top = Pitch.half(state.teams ? state.teams.dark.length : Math.ceil(max / 2));
    const bottom = Pitch.half(state.teams ? state.teams.white.length : Math.floor(max / 2)).map(Pitch.mirror);

    if (state.teams) {
      const place = (team, spots, side) => {
        const keepersFirst = [...team].sort((a, b) => b.gk - a.gk);
        return keepersFirst.map((person, i) => ({ spot: spots[i], person, side }));
      };
      return [...place(state.teams.dark, top, "dark"), ...place(state.teams.white, bottom, "white")];
    }

    // Keepers take the goals. Everyone else fills both halves evenly, goals last.
    const goals = [top[0], bottom[0]].filter(Boolean);
    const field = [];
    for (let i = 1; i < top.length; i += 1) {
      field.push(top[i]);
      if (bottom[i]) field.push(bottom[i]);
    }
    const playing = state.people.filter((p) => p.status === "yes");
    const keepers = playing.filter((p) => p.gk).slice(0, goals.length);
    const others = playing.filter((p) => !keepers.includes(p));
    const free = [...field, ...goals.slice(keepers.length)];
    return [
      ...keepers.map((person, i) => ({ spot: goals[i], person })),
      ...free.map((spot, i) => ({ spot, person: others[i] })),
    ];
  };

  const drawPitch = () => {
    const drawn = new Set();
    pitch.querySelectorAll(".player").forEach((el) => el.remove());
    placePlayers().forEach(({ spot, person, side }, i) => {
      const el = document.createElement("div");
      el.className = `player ${person ? side || "" : "free"}`;
      el.style.left = `${spot[0]}%`;
      el.style.top = `${spot[1]}%`;
      el.append(Pitch.shirt(person ? initials(person) : ""));
      if (person) {
        el.title = person.name;
        el.classList.toggle("me", String(person.id) === meId);
        if (!onPitch.has(person.id)) {
          el.classList.add("drops");
          el.style.animationDelay = onPitch.size ? "0ms" : `${i * 45}ms`;
        }
        drawn.add(person.id);
      }
      pitch.append(el);
    });
    onPitch.clear();
    drawn.forEach((id) => onPitch.add(id));
  };

  // Day turns to dusk as the squad fills. The last spots bring the night, and the lights.
  const drawSky = () => {
    const { yes } = state.counts;
    const max = state.max_players;
    const clamp = (n) => Math.max(0, Math.min(1, n));
    const full = yes >= max;
    board.style.setProperty("--dusk", clamp((yes / max - 0.3) / 0.4));
    board.style.setProperty("--night", full ? 1 : clamp((yes - max + 3) / 6));
    board.style.setProperty("--lights", full ? 1 : 0);
  };

  // --- the answer --------------------------------------------------------------

  const words = (me) => {
    const { spots_remaining: spots } = state.counts;
    const name = firstName(me);
    if (state.teams) {
      const side = ["dark", "white"].find((s) => state.teams[s].some((p) => p.id === me.id));
      if (side) {
        const where = `You’re in ${side === "dark" ? "Dark" : "White"}, ${name}`;
        return [where, state.locked ? "The teams are out." : "The teams are out. If you can’t come, say so now."];
      }
    }
    if (me.status === "yes") {
      if (state.locked) return [`You’re in, ${name}`, "Sign-up is closed. The teams come next."];
      return [`You’re in, ${name}`, spots ? "Plans changed? Drag the ball back." : "The squad is full and the floodlights are on."];
    }
    if (me.status === "wait") {
      return [`You’re number ${me.wait_position} on the waiting list`, `The squad is full, ${name}. If a spot opens, you move up.`];
    }
    if (state.locked) return ["Sign-up is closed", `See you next week, ${name}.`];
    if (me.status === "no") return [`Maybe next week, ${name}`, "Plans changed? Drag the ball to I’m in."];
    if (!spots) return [`${name}, are you playing?`, "The squad is full. Say I’m in to join the waiting list."];
    return [`${name}, are you playing?`, "Drag the ball, or tap an answer."];
  };

  const restingSide = (me) => ({ yes: 1, wait: 1, no: -1 })[me?.status] || 0;
  const reach = () => (track.clientWidth - ball.offsetWidth) / 2 - 8;
  const moveBall = (x) => { ball.style.transform = `translateX(${x}px) rotate(${x * 2}deg)`; };

  const drawReply = () => {
    const me = findMe();
    $("[data-who]").hidden = Boolean(me);
    $("[data-reply]").hidden = !me;
    $(".board").dataset.stage = me ? "reply" : "pick";
    if (!me) return;
    const [headline, detail] = words(me);
    $("[data-headline]").textContent = headline;
    $("[data-detail]").textContent = detail;
    $("[data-switch]").textContent = `Not ${firstName(me)}?`;
    track.hidden = state.locked;
    keeperLabel.hidden = state.locked || me.status !== "yes";
    keeperBox.checked = me.gk;
    $('.reply-extra [data-answer="clear"]').hidden = state.locked || !me.status;
    track.querySelectorAll("[data-answer]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.answer === "yes" ? restingSide(me) === 1 : restingSide(me) === -1));
    });
    if (!track.hidden) moveBall(restingSide(me) * reach());
  };

  // --- the lists below ---------------------------------------------------------

  const drawLists = () => {
    Object.entries(state.counts).forEach(([key, value]) => {
      document.querySelectorAll(`[data-count="${key}"]`).forEach((el) => { el.textContent = value; });
    });
    document.querySelectorAll("[data-roster-list]").forEach((list) => {
      const key = list.dataset.rosterList;
      const people = state.people.filter((p) => (p.status || "pending") === key);
      if (key === "wait") people.sort((a, b) => a.wait_position - b.wait_position);
      list.replaceChildren(...people.map((person) => {
        const li = document.createElement("li");
        li.textContent = key === "wait" ? `${person.wait_position}. ${person.name}` : person.name;
        if (person.gk && key === "yes") {
          const badge = document.createElement("span");
          badge.className = "badge";
          badge.textContent = "Keeper";
          li.append(" ", badge);
        }
        return li;
      }));
      if (!people.length) {
        const li = document.createElement("li");
        li.className = "muted";
        li.textContent = "Nobody";
        list.append(li);
      }
    });
  };

  const drawEvents = () => {
    if (!state.events.length) return;
    $("[data-event-list]").replaceChildren(...state.events.map((event) => {
      const row = document.createElement("tr");
      ["date", "time", "actor", "activity"].forEach((key) => {
        const cell = document.createElement("td");
        cell.textContent = event[key] || "";
        row.append(cell);
      });
      return row;
    }));
  };

  const render = () => {
    drawSky();
    drawPitch();
    drawReply();
    drawLists();
    drawEvents();
  };

  // --- saving ------------------------------------------------------------------

  const showError = (message) => {
    const alerts = $("[data-alerts]");
    alerts.replaceChildren();
    if (!message) return;
    const alert = document.createElement("div");
    alert.className = "alert error";
    alert.textContent = message;
    alerts.append(alert);
    alert.scrollIntoView({ block: "nearest" });
  };

  const save = async (answer) => {
    if (saving || !meId) return;
    saving = true;
    showError("");
    if (answer === "yes" || answer === "no") moveBall((answer === "yes" ? 1 : -1) * reach());
    try {
      const response = await fetch(board.dataset.updateUrl, {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRF-Token": window.__csrfToken },
        body: new URLSearchParams({ person_id: meId, action: answer }),
        signal: AbortSignal.timeout?.(15000),
      });
      const result = await response.json();
      if (result.people) state = result;
      if (!response.ok) showError(result.message || "Your answer was not saved. Try again.");
    } catch {
      showError("Your answer was not saved. Check your connection and try again.");
    } finally {
      saving = false;
      render();
    }
  };

  board.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset.personId) setMe(button.dataset.personId);
    else if ("switch" in button.dataset) { setMe(null); filter.focus(); }
    else if (button.dataset.answer) {
      const same = { yes: 1, no: -1 }[button.dataset.answer] === restingSide(findMe());
      if (!same) save(button.dataset.answer);
    }
  });

  keeperBox.addEventListener("change", () => save(keeperBox.checked ? "gk" : "yes"));

  filter.addEventListener("input", () => {
    const query = filter.value.trim().toLowerCase();
    document.querySelectorAll("[data-who-list] li").forEach((li) => {
      li.hidden = !li.textContent.toLowerCase().includes(query);
    });
  });

  // --- dragging the ball ---------------------------------------------------------

  let drag = null;
  ball.addEventListener("pointerdown", (event) => {
    if (saving) return;
    ball.setPointerCapture(event.pointerId);
    drag = { from: event.clientX, start: restingSide(findMe()) * reach(), x: null };
    ball.classList.add("dragging");
  });
  ball.addEventListener("pointermove", (event) => {
    if (!drag) return;
    drag.x = Math.max(-reach(), Math.min(reach(), drag.start + event.clientX - drag.from));
    moveBall(drag.x);
  });
  const drop = (event) => {
    if (!drag) return;
    const { x } = drag;
    drag = null;
    ball.classList.remove("dragging");
    const side = event.type === "pointerup" && x !== null && Math.abs(x) > reach() / 2 ? Math.sign(x) : 0;
    if (side && side !== restingSide(findMe())) save(side === 1 ? "yes" : "no");
    else drawReply();
  };
  ball.addEventListener("pointerup", drop);
  ball.addEventListener("pointercancel", drop);

  // --- answers from other phones -------------------------------------------------

  const refresh = async () => {
    const before = state;
    try {
      const response = await fetch(board.dataset.stateUrl, { cache: "no-store" });
      if (!response.ok) return;
      const next = await response.json();
      // Someone using this phone goes first, so drop what arrives while they answer.
      if (saving || drag || state !== before || JSON.stringify(next) === JSON.stringify(state)) return;
      state = next;
      render();
    } catch {} // offline: the next round tries again
  };
  setInterval(() => { if (!document.hidden) refresh(); }, 30000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

  window.addEventListener("resize", drawReply);
  if (meId && !findMe()) setMe(null); // the player was archived or deleted
  Pitch.drawLines(pitch);
  render();
})();
