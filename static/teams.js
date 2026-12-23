// The organiser's pitch: drag a player onto someone in the other team to swap them.
(() => {
  const $ = (selector) => document.querySelector(selector);
  const board = $("[data-team-board]");
  const pitch = $("[data-team-pitch]");
  const data = JSON.parse($("#teams-data").textContent);
  let { teams } = data;
  let picked = null; // the player tapped first, waiting for the second tap
  let note = "";
  let saving = false;

  const isNarrow = () => pitch.clientWidth < 680;
  const tokens = new Map(); // player id to its button, kept so a swap slides into place

  const lineup = () => ["dark", "white"].flatMap((side) => {
    const players = [...teams[`team_${side}`]].sort((a, b) => b.gk - a.gk);
    const spots = Pitch.half(players.length);
    return players.map((player, i) => ({ player, side, spot: side === "dark" ? spots[i] : Pitch.mirror(spots[i]) }));
  });

  const verdict = () => {
    if (saving) return "Saving the swap…";
    if (picked) return `Now pick who swaps with ${picked.player.name}.`;
    const { dark, white, diff } = teams.totals;
    const balance = diff < 0.35 ? "Evenly matched." : `${dark > white ? "Dark" : "White"} is stronger by ${diff.toFixed(1)}.`;
    return `${note} ${balance} ${data.canSwap && !note ? "Drag players between the teams to swap them." : ""}`.trim();
  };

  const makeToken = (id) => {
    const el = document.createElement(data.canSwap ? "button" : "div");
    if (data.canSwap) el.type = "button";
    el.className = "team-player";
    pitch.append(el);
    if (data.canSwap) makeDraggable(el, id);
    return el;
  };

  const draw = () => {
    const narrow = isNarrow();
    pitch.classList.toggle("is-narrow", narrow);
    Pitch.drawLines(pitch, !narrow);
    lineup().forEach(({ player, side, spot: [across, depth] }) => {
      if (!tokens.has(player.id)) tokens.set(player.id, makeToken(player.id));
      const el = tokens.get(player.id);
      const name = document.createElement("span");
      name.className = "team-player-name";
      name.textContent = player.name;
      el.replaceChildren(Pitch.shirt(Number(player.score || 0).toFixed(1)), name);
      if (player.gk) {
        const keeper = document.createElement("span");
        keeper.className = "team-player-keeper";
        keeper.textContent = "Keeper";
        el.append(keeper);
      }
      el.style.left = `${narrow ? across : depth}%`;
      el.style.top = `${narrow ? depth : across}%`;
      el.classList.toggle("dark", side === "dark");
      el.classList.toggle("white", side === "white");
      el.classList.toggle("picked", picked?.player.id === player.id);
      if (data.canSwap) el.setAttribute("aria-pressed", String(picked?.player.id === player.id));
    });
    const { dark, white } = teams.totals;
    $('[data-total="dark"]').textContent = dark.toFixed(1);
    $('[data-total="white"]').textContent = white.toFixed(1);
    $("[data-plank]").style.transform = `rotate(${Math.max(-7, Math.min(7, (white - dark) * 1.6))}deg)`;
    $("[data-verdict]").textContent = verdict();
  };

  // --- swapping ------------------------------------------------------------------

  const find = (id) => lineup().find(({ player }) => player.id === id);

  const swap = async (a, b) => {
    const [dark, white] = a.side === "dark" ? [a, b] : [b, a];
    picked = null;
    saving = true;
    draw();
    try {
      const response = await fetch(data.swapUrl, {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRF-Token": window.__csrfToken },
        body: new URLSearchParams({ action: "teams_swap", dark_id: dark.player.id, white_id: white.player.id }),
      });
      const result = await response.json();
      if (result.step !== data.step) {
        location.reload(); // e.g. teams that were already sent now need sending again
        return;
      }
      teams = result.teams;
      note = `Swapped ${dark.player.name} and ${white.player.name}.`;
    } catch (error) {
      if (error instanceof SyntaxError) {
        location.reload(); // logged out, or the teams changed: the page shows what happened
        return;
      }
      note = "The swap was not saved. Check your connection.";
    }
    saving = false;
    draw();
  };

  const tap = (id) => {
    const player = find(id);
    note = "";
    if (picked?.player.id === id) picked = null;
    else if (picked && picked.side !== player.side) return swap(picked, player);
    else picked = player;
    draw();
  };

  const nearest = (x, y, side) => {
    const box = pitch.getBoundingClientRect();
    const distance = ({ player }) => {
      const el = tokens.get(player.id);
      return Math.hypot(box.left + el.offsetLeft - x, box.top + el.offsetTop - y);
    };
    const target = lineup().filter((p) => p.side !== side).sort((a, b) => distance(a) - distance(b))[0];
    return target && distance(target) < 90 ? target : null;
  };

  function makeDraggable(el, id) {
    let from = null;
    let target = null;
    let moved = false;
    const aim = (next) => {
      if (target) tokens.get(target.player.id).classList.remove("target");
      target = next;
      if (target) tokens.get(target.player.id).classList.add("target");
    };
    el.addEventListener("pointerdown", (event) => {
      moved = false;
      if (saving) return;
      from = [event.clientX, event.clientY];
      el.setPointerCapture(event.pointerId);
    });
    el.addEventListener("pointermove", (event) => {
      if (!from) return;
      const dx = event.clientX - from[0];
      const dy = event.clientY - from[1];
      if (!moved && Math.hypot(dx, dy) < 6) return;
      moved = true;
      el.classList.add("dragging");
      el.style.setProperty("--dx", `${dx}px`);
      el.style.setProperty("--dy", `${dy}px`);
      aim(nearest(event.clientX, event.clientY, find(id).side));
    });
    const drop = (event) => {
      if (!from) return;
      from = null;
      const onto = event.type === "pointerup" ? target : null;
      aim(null);
      el.classList.remove("dragging");
      el.style.removeProperty("--dx");
      el.style.removeProperty("--dy");
      if (moved && onto) swap(find(id), onto);
    };
    el.addEventListener("pointerup", drop);
    el.addEventListener("pointercancel", drop);
    el.addEventListener("click", () => {
      if (moved || saving) moved = false;
      else tap(id);
    });
  }

  // --- text for Facebook -----------------------------------------------------------

  const introLines = [
    "Friday football: where tactics go to die and friendships get stronger.",
    "Matchday roll call. If you’re late, you’re automatically in the subs… emotionally.",
    "Today’s strategy: vibes, hydration, and pretending we stretched.",
    "Two teams enter. One team leaves. Everyone complains about the refs.",
    "If you hear someone shouting 'man on', it’s probably too late.",
    "No VAR, no mercy. Let’s go.",
    "Boots on, excuses ready. Here we go.",
    "Who needs formation when you have chaos and one guy still warming up in jeans?",
  ];

  const formatTeamList = (label, players) => {
    const lines = [`# ${label}`];
    (players || []).forEach((p, idx) => {
      const name = (p && (p.name || p['name'])) ? (p.name || p['name']) : '';
      const isGk = !!(p && (p.gk || p['gk']));
      const suffix = isGk ? " (GK)" : "";
      lines.push(`${idx + 1} ${name}${suffix}`);
    });
    return lines.join("\n");
  };

  const copyText = async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.left = '-9999px';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
        return true;
      } catch {
        return false;
      }
    }
  };

  const copyButton = $("[data-copy-teams]");
  copyButton.addEventListener("click", async () => {
    const intro = introLines[Math.floor(Math.random() * introLines.length)];
    const text = [
      `${intro} (${data.matchDate})`,
      "",
      formatTeamList("WHITE", teams.team_white),
      "",
      "====================",
      "",
      formatTeamList("DARK", teams.team_dark),
    ].join("\n");
    if (!(await copyText(text))) {
      window.prompt("Copy this text:", text);
      return;
    }
    copyButton.textContent = "Copied";
    setTimeout(() => { copyButton.textContent = "Copy Facebook text"; }, 1200);
  });

  window.addEventListener("resize", draw);
  draw();
})();
