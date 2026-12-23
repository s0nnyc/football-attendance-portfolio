// Shared by the player page (board.js) and the organiser page (teams.js).
window.Pitch = (() => {
  const SHIRT = "M14 2 L3 8 L7 18 L11 16 V38 H33 V16 L37 18 L41 8 L30 2 Q22 9 14 2Z";
  const SVG = "http://www.w3.org/2000/svg";

  const svg = (viewBox, paths) => {
    const el = document.createElementNS(SVG, "svg");
    el.setAttribute("viewBox", viewBox);
    el.setAttribute("aria-hidden", "true");
    paths.forEach(([d, className]) => {
      const path = document.createElementNS(SVG, "path");
      path.setAttribute("d", d);
      path.setAttribute("class", className);
      el.append(path);
    });
    return el;
  };

  // Places for one team, keeper first, as [across, depth] in % of the pitch.
  // Depth is measured from the team's own goal, so 50 is the halfway line.
  const half = (n) => {
    if (n < 1) return [];
    const rows = [];
    for (let left = n - 1, size = 3; left > 0; size = size === 3 ? 2 : 3) {
      rows.push(Math.min(size, left));
      left -= size;
    }
    const spots = [[50, 7]];
    let wide = false;
    rows.forEach((size, i) => {
      const depth = rows.length === 1 ? 28 : 19 + (24 * i) / (rows.length - 1);
      let across = [50];
      if (size === 3) across = [18, 50, 82];
      if (size === 2) {
        across = wide ? [16, 84] : [31, 69];
        wide = !wide;
      }
      across.forEach((x, k) => spots.push([x, size === 3 && k === 1 ? depth + 1 : depth]));
    });
    return spots;
  };

  const mirror = ([x, y]) => [100 - x, 100 - y];

  const drawLines = (pitch, landscape = false) => {
    const el = landscape
      ? svg("0 0 1160 470", [
          ["M0 0h116v470H0zM232 0h116v470H232zM464 0h116v470H464zM696 0h116v470H696zM928 0h116v470H928z", "stripe"],
          ["M1 1h1158v468H1zM580 1v468M1 135h130v200H1M1159 135h-130v200h130M520 235a60 60 0 1 0 120 0a60 60 0 1 0-120 0", "line"],
        ])
      : svg("0 0 350 400", [
          ["M0 0h350v50H0zM0 100h350v50H0zM0 200h350v50H0zM0 300h350v50H0z", "stripe"],
          ["M1 1h348v398H1zM1 200h348M105 1v48h140V1M105 399v-48h140v48M129 200a46 46 0 1 0 92 0a46 46 0 1 0-92 0", "line"],
        ]);
    el.setAttribute("preserveAspectRatio", "none");
    el.setAttribute("class", "pitch-lines");
    pitch.querySelector(".pitch-lines")?.remove();
    pitch.prepend(el);
  };

  const shirt = (text) => {
    const el = document.createElement("span");
    el.className = "shirt";
    const label = document.createElement("span");
    label.textContent = text;
    el.append(svg("0 0 44 40", [[SHIRT, "shirt-shape"]]), label);
    return el;
  };

  return { half, mirror, drawLines, shirt };
})();
