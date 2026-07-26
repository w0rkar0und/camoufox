"use strict";

const fs = require("fs");
const path = require("path");
const Module = require("module");

const TOKEN_PREFIX = "__CAMOUFOX_CONTEXT__:";
const CONTEXT_CREATION =
  'const { browserContextId } = await this.session.send("Browser.createBrowserContext", { removeOnDetach: true });';

function transformedContextCreation() {
  return `const camoufoxContextPayload = (() => {
          const sentinel = options2.timezoneId;
          if (typeof sentinel !== "string" || !sentinel.startsWith("${TOKEN_PREFIX}"))
            return null;
          const token = sentinel.slice(${TOKEN_PREFIX.length});
          if (!/^[0-9a-f]{32}$/.test(token))
            throw new Error("Invalid Camoufox context token");
          const registry = process.env.CAMOUFOX_CONTEXT_REGISTRY;
          if (!registry)
            throw new Error("Camoufox context hook is not configured");
          const payloadPath = require("path").join(registry, token + ".json");
          const payload = JSON.parse(require("fs").readFileSync(payloadPath, "utf8"));
          require("fs").unlinkSync(payloadPath);
          if (payload.timezoneId)
            options2.timezoneId = payload.timezoneId;
          else
            delete options2.timezoneId;
          return payload;
        })();
        ${CONTEXT_CREATION}
        if (camoufoxContextPayload) {
          await this.session.send("Browser.setContextFingerprint", {
            browserContextId,
            fingerprint: camoufoxContextPayload.fingerprint
          });
        }`;
}

function transformPlaywrightSource(source, filename) {
  if (!filename.endsWith(`${path.sep}lib${path.sep}coreBundle.js`))
    return source;
  const matches = source.split(CONTEXT_CREATION).length - 1;
  if (matches !== 1)
    throw new Error(
      `Unsupported Playwright Firefox driver: expected one context creation site, found ${matches}`
    );
  return source.replace(CONTEXT_CREATION, transformedContextCreation());
}

function installHook() {
  const originalLoader = Module._extensions[".js"];
  Module._extensions[".js"] = function camoufoxLoader(module, filename) {
    if (!filename.endsWith(`${path.sep}lib${path.sep}coreBundle.js`))
      return originalLoader(module, filename);
    const source = fs.readFileSync(filename, "utf8");
    module._compile(transformPlaywrightSource(source, filename), filename);
  };
}

if (require.main === module && process.argv[2] === "--check") {
  const filename = path.resolve(process.argv[3]);
  const source = fs.readFileSync(filename, "utf8");
  const matches = source.split(CONTEXT_CREATION).length - 1;
  const transformed = transformPlaywrightSource(source, filename);
  process.stdout.write(JSON.stringify({
    contextCreationMatches: matches,
    hookInstalled: true,
    selfContainedRuntimeImports:
      transformed.includes('require("path").join') &&
      transformed.includes('require("fs").readFileSync')
  }));
} else if (process.env.CAMOUFOX_HOOK_CHECK_ONLY !== "1") {
  installHook();
}

module.exports = { installHook, transformPlaywrightSource };
