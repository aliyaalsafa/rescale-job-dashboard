// Run inside Docker. An HTML response alone cannot prove Vite reaches Django.
import { setTimeout as wait } from "node:timers/promises";

const origin = "http://127.0.0.1:5173";
const deadline = Date.now() + 30_000;
while (Date.now() < deadline) {
  try {
    const signal = AbortSignal.timeout(3000);
    const html = await fetch(origin, { signal });
    const page = await fetch(origin + "/api/jobs/?limit=1", { signal });
    if (html.ok && page.ok && Array.isArray((await page.json()).results)) {
      process.exit(0);
    }
  } catch {
    // Vite may still be opening the port.
  }
  await wait(500);
}
throw new Error("Dashboard or API proxy failed to start. Check docker compose logs frontend backend.");
