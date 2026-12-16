import { agent } from "@/lib/server/agent";
import { ApiError } from "@/lib/server/http";

// 15 Dec (M43): "Download my data" in Settings. The agent's zip of every table it keeps for the account
// (`GET /account/export`), passed through as a download.
export async function GET() {
  try {
    const zip = await agent.exportAccount();
    const day = new Date().toISOString().slice(0, 10);
    return new Response(zip as unknown as BodyInit, {
      headers: {
        "content-type": "application/zip",
        "content-disposition": `attachment; filename="wera-data-${day}.zip"`,
        "cache-control": "no-store",
      },
    });
  } catch (err) {
    if (err instanceof ApiError) return Response.json({ error: { code: err.code, message: err.message } }, { status: err.status });
    throw err;
  }
}
