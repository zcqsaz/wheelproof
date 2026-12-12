(() => {
  "use strict";

  const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/";
  const PACKAGING = "https://files.pythonhosted.org/packages/df/b2/87e62e8c3e2f4b32e5fe99e0b86d576da1312593b39f47d8ceef365e95ed/packaging-26.2-py3-none-any.whl";
  const PACKAGING_INTEGRITY = "sha256-X8RSNrlEYQf/JBXOd8gHzuKGLLb6wiuKc4JtBpOwmA4=";
  const resolverURL = new URL("./resolver.py", document.currentScript.src);
  const pypiMetadataURL = /^https:\/\/pypi\.org\/(?:simple\/[a-z0-9-]+\/|pypi\/[a-z0-9-]+\/[0-9][a-zA-Z0-9.%_-]*\/json)$/;

  // Ask the resolver for each request, then replay that stage with the Fetch response.
  // URL construction, response validation, wheel selection and verification stay in resolver.py.
  const adapter = `
import json

import httpx
import resolver


class MetadataRequest(Exception):
    pass


def resolve_step(query_json, candidate_json, response_url, status, body):
    def browser_get(url, *, headers, timeout):
        if url != response_url:
            raise MetadataRequest(url, headers["Accept"], timeout)
        request = httpx.Request("GET", url)
        if not status:
            raise httpx.RequestError("Fetch failed", request=request)
        return httpx.Response(status, text=body, request=request)

    original_get = resolver.httpx.get
    resolver.httpx.get = browser_get
    try:
        if candidate_json:
            result = resolver.verify(json.loads(candidate_json))
        else:
            result = resolver.plan(**json.loads(query_json))
        return json.dumps({"result": result})
    except MetadataRequest as exc:
        return json.dumps({"request": exc.args})
    except (ValueError, RuntimeError, TypeError) as exc:
        return json.dumps({"error": str(exc)})
    finally:
        resolver.httpx.get = original_get


resolve_step
`;

  async function initialize() {
    const [module, source, packaging] = await Promise.all([
      import(`${PYODIDE}pyodide.mjs`),
      fetch(resolverURL, { redirect: "error", signal: AbortSignal.timeout(30000) }),
      fetch(PACKAGING, {
        credentials: "omit",
        redirect: "error",
        integrity: PACKAGING_INTEGRITY,
        signal: AbortSignal.timeout(30000),
      }),
    ]);
    if (!source.ok || !packaging.ok) throw new Error("Could not load the browser resolver files.");
    const [pyodide, code, wheel] = await Promise.all([
      module.loadPyodide({ indexURL: PYODIDE }),
      source.text(),
      packaging.arrayBuffer(),
    ]);
    // Match requirements.txt because Pyodide's bundled packaging has a different version.
    const sitePackages = pyodide.runPython('import sysconfig; sysconfig.get_path("purelib")');
    pyodide.unpackArchive(wheel, "zip", { extractDir: sitePackages });
    await pyodide.loadPackage(["httpx", "idna"]);
    pyodide.FS.writeFile(`${pyodide.FS.cwd()}/resolver.py`, code);
    return pyodide.runPython(adapter);
  }

  let runtime;

  async function resolveStage(step, query, candidate, signal) {
    signal?.throwIfAborted();
    const pending = JSON.parse(step(query, candidate, "", 0, ""));
    if (pending.error) throw new Error(pending.error);
    const [url, accept, timeout] = pending.request;
    if (!pypiMetadataURL.test(url)) throw new Error("Unexpected PyPI metadata URL.");

    const deadline = AbortSignal.timeout(timeout * 1000);
    let status = 0;
    let body = "";
    try {
      const response = await fetch(url, {
        headers: { Accept: accept },
        cache: "no-store",
        credentials: "omit",
        redirect: "error",
        signal: signal ? AbortSignal.any([signal, deadline]) : deadline,
      });
      if (response.ok) body = await response.text();
      status = response.status;
    } catch {
      signal?.throwIfAborted();
      // An HTTPX request error produces the same public message as the server.
    }

    signal?.throwIfAborted();
    const completed = JSON.parse(step(query, candidate, url, status, body));
    if (!completed.result) throw new Error(completed.error || "Unexpected resolver response.");
    return completed.result;
  }

  window.resolveLive = async (input, signal) => {
    signal?.throwIfAborted();
    const query = JSON.stringify(input);
    runtime ??= initialize().catch((error) => {
      runtime = undefined;
      throw new Error(`Could not start the browser resolver. ${error.message}`);
    });
    const step = await runtime;
    let row = await resolveStage(step, query, "", signal);
    const trace = [{ tool: "inspect_matrix", detail: row.reason }];
    if (row.status === "candidate") {
      row = await resolveStage(step, query, JSON.stringify(row), signal);
      const unique = new Set(row.artifacts.map(({ filename }) => filename)).size;
      trace.push({ tool: "verify_pin", detail: `Compared ${unique} distinct file record(s) with PyPI release JSON.` });
    }
    return { ...row, trace };
  };
})();
