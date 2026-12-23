// Passes requests under app-<tab id>/ to the demo page in that tab, which has the Python app.
const base = new URL("./", self.location.href);
const APP = /^app-([0-9a-f]+)\/(.*)$/;
const ANSWER_WITHIN_MS = 3000;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

const ask = async (id, request) => {
  const pages = (await self.clients.matchAll({ type: "window", includeUncontrolled: true }))
    .filter((client) => client.url.startsWith(base.href) && !APP.test(client.url.slice(base.href.length)));
  return new Promise((resolve) => {
    // Nobody answers when the tab this address came from is closed.
    const timer = setTimeout(() => resolve(null), pages.length ? ANSWER_WITHIN_MS : 0);
    pages.forEach((page) => {
      const { port1, port2 } = new MessageChannel();
      port1.onmessage = ({ data }) => {
        if (data.accepted) clearTimeout(timer);
        else resolve(data);
      };
      page.postMessage({ id, request }, [port2]);
    });
  });
};

const respond = async (request, id) => {
  const headers = Object.fromEntries(request.headers);
  if (request.referrer) headers.Referer = request.referrer;
  const answer = await ask(id, {
    method: request.method,
    url: request.url,
    headers,
    body: await request.arrayBuffer(),
  });
  if (!answer) return Response.redirect(base.href);
  const responseHeaders = new Headers(answer.headers);
  if (answer.status >= 300 && answer.status < 400 && responseHeaders.has("Location")) {
    return Response.redirect(new URL(responseHeaders.get("Location"), request.url), answer.status);
  }
  const empty = answer.status === 204 || answer.status === 304;
  return new Response(empty ? null : answer.body, { status: answer.status, headers: responseHeaders });
};

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (!request.url.startsWith(base.href)) return;
  const match = request.url.slice(base.href.length).match(APP);
  if (!match) return;
  const [, id, path] = match;
  // Styles, scripts and fonts are plain files, and the browser can cache those.
  if (path.startsWith("static/")) event.respondWith(fetch(new URL(path, base)));
  else event.respondWith(respond(request, id));
});
