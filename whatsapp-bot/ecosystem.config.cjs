// Single-process PM2 configuration ONLY.
// CRITICAL: Baileys maintains live Signal E2EE state over a persistent Noise WebSocket.
// Running instances > 1 or exec_mode: "cluster" corrupts sessions and triggers WhatsApp bans.
module.exports = {
  apps: [
    {
      name: "evfleetos-whatsapp-bot",
      script: "src/index.js",
      instances: 1,
      exec_mode: "fork",
      autorestart: true,
      max_restarts: 5,
      restart_delay: 5000,
      watch: false,
      env: {
        NODE_ENV: "production",
      },
    },
  ],
};
