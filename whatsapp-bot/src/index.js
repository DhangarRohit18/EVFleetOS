import fs from "node:fs";
import path from "node:path";
import pino from "pino";
import { BackendClient } from "./backendClient.js";
import { WhatsAppGateway } from "./baileysGateway.js";
import { loadConfig } from "./config.js";
import { createGatewayServer } from "./server.js";

function acquireSingleProcessLock(lockPath) {
  fs.mkdirSync(path.dirname(lockPath), { recursive: true });
  if (fs.existsSync(lockPath)) {
    const existingPid = Number(fs.readFileSync(lockPath, "utf8").trim());
    if (Number.isFinite(existingPid) && existingPid > 0 && existingPid !== process.pid) {
      try {
        process.kill(existingPid, 0);
        throw new Error(
          `Another EV FleetOS whatsapp-bot process (PID ${existingPid}) is already running. Single-process execution is strictly required.`
        );
      } catch (err) {
        if (err.code !== "ESRCH") throw err;
      }
    }
  }
  fs.writeFileSync(lockPath, String(process.pid), "utf8");
  return () => {
    try {
      if (fs.existsSync(lockPath) && fs.readFileSync(lockPath, "utf8").trim() === String(process.pid)) {
        fs.unlinkSync(lockPath);
      }
    } catch {
      // ignore cleanup error
    }
  };
}

async function main() {
  if (process.env.NODE_APP_INSTANCE && process.env.NODE_APP_INSTANCE !== "0") {
    throw new Error("PM2 cluster mode detected (NODE_APP_INSTANCE != 0). Set instances: 1 and exec_mode: fork.");
  }

  const config = loadConfig();
  const releaseLock = acquireSingleProcessLock(config.lockFilePath);
  const logger = pino({ level: process.env.LOG_LEVEL || "info" });

  const backendClient = new BackendClient({
    baseUrl: config.backendBaseUrl,
    botApiKey: config.botServiceApiKey,
  });

  const gateway = new WhatsAppGateway({ config, backendClient, logger });
  const { server, closeAll } = createGatewayServer({ config, gateway });

  await new Promise((resolve) => {
    server.listen(config.port, config.host, resolve);
  });
  logger.info(
    { host: config.host, port: config.port, baileys: "7.2.4", sqliteDbPath: config.sqliteDbPath },
    "EV FleetOS single-process WhatsApp gateway listening"
  );

  await gateway.startSocket();

  const shutdown = async (signal) => {
    logger.info({ signal }, "Shutting down WhatsApp gateway...");
    await gateway.stop();
    await closeAll();
    releaseLock();
    process.exit(0);
  };

  process.once("SIGINT", () => void shutdown("SIGINT"));
  process.once("SIGTERM", () => void shutdown("SIGTERM"));
}

main().catch((err) => {
  console.error("Fatal whatsapp-bot startup error:", err);
  process.exit(1);
});
