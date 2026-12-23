// The page around the demo. The app itself is the real Flask app, running in python-worker.js.
// It is shown in a frame whose requests go: frame -> sw.js -> this page -> python-worker.js.
import { clearSaved } from "./saved.js";

const $ = (selector) => document.querySelector(selector);
const frame = $("[data-app]");
const loading = $("[data-loading]");
// Each tab runs its own app, so its addresses carry the tab's own id.
const id = crypto.randomUUID().slice(0, 8);
const root = new URL(`app-${id}/`, location.href);

const fail = (message) => {
  loading.classList.add("is-stopped");
  loading.hidden = false;
  frame.hidden = true;
  $("[data-status]").textContent = message;
};

$("[data-reset]").addEventListener("click", async () => {
  await clearSaved();
  try { localStorage.removeItem("footballAttendance.mePersonId"); } catch {}
  location.reload();
});

const startPython = () => new Promise((resolve, reject) => {
  const worker = new Worker("python-worker.js", { type: "module" });
  worker.onmessage = ({ data }) => (data.ready ? resolve(worker) : reject(new Error(data.error)));
  worker.onerror = (event) => reject(new Error(event.message || "worker failed"));
  worker.postMessage({ root: root.href });
});

const startServiceWorker = async () => {
  await navigator.serviceWorker.register("sw.js");
  await navigator.serviceWorker.ready;
};

if (!("serviceWorker" in navigator)) {
  fail("This browser can't run the demo, often because of a private window. Try a normal window, or see the code.");
} else {
  try {
    const [worker] = await Promise.all([startPython(), startServiceWorker()]);
    navigator.serviceWorker.addEventListener("message", ({ data, ports }) => {
      if (data.id !== id) return; // meant for a demo in another tab
      ports[0].postMessage({ accepted: true });
      worker.postMessage({ request: data.request }, [ports[0]]);
    });
    navigator.serviceWorker.startMessages();
    frame.addEventListener("load", () => {
      loading.hidden = true;
      frame.hidden = false;
    }, { once: true });
    frame.src = root.href;
  } catch (error) {
    console.error(error);
    fail("The demo didn't start. Reload the page, or press “Start again” to clear what you saved.");
  }
}
