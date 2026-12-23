// Runs the Flask app with Pyodide (Python compiled for the browser) and answers its requests.
import { loadPyodide } from "./pyodide/pyodide.mjs";
import { loadSaved, save } from "./saved.js";

const DB_PATH = "/data/attendance.db";
let python;
let handle;

const start = async (root) => {
  const [pyodide, app, saved] = await Promise.all([
    loadPyodide(),
    fetch("app.zip").then((response) => {
      if (!response.ok) throw new Error("app.zip is missing");
      return response.arrayBuffer();
    }),
    loadSaved(),
  ]);
  python = pyodide;
  python.unpackArchive(app, "zip", { extractDir: "/app" });
  python.FS.mkdirTree("/data");
  if (saved) python.FS.writeFile(DB_PATH, saved);
  python.runPython("import sys; sys.path.insert(0, '/app')");
  handle = python.pyimport("browser_server").start(root, DB_PATH);
};

const answer = async ({ method, url, headers, body }, port) => {
  const result = handle(method, url, python.toPy(headers), python.toPy(new Uint8Array(body)));
  const [status, responseHeaders, responseBody] = result.toJs();
  result.destroy();
  if (method !== "GET") await save(python.FS.readFile(DB_PATH));
  port.postMessage({ status, headers: responseHeaders, body: responseBody });
};

self.onmessage = async ({ data, ports }) => {
  if (data.root) {
    try {
      await start(data.root);
      self.postMessage({ ready: true });
    } catch (error) {
      self.postMessage({ error: String(error) });
    }
    return;
  }
  try {
    await answer(data.request, ports[0]);
  } catch (error) {
    console.error(error);
    ports[0].postMessage({ status: 500, headers: [["Content-Type", "text/plain"]], body: "The demo hit an error. Press “Start again”." });
  }
};
