# Start an agent and send a task

![Enter a task in New agent and launch it. Send a prompt from the composer and open the reply in Reader](../images/guides/start-an-agent.gif)

1. Open **New agent** in the upper left. Enter a task, pick a model and working folder, and select **Launch**.
2. Select the new agent in the list. Type a request in the composer below the terminal and press **Enter**.
3. Use the Reader icon in the pane header to follow the work as it happens and see the reply.

Choose a scientist’s portrait to set the name. You can change the adjective. For DeepSeek and local models, choose dsh or Hermes under **Harness** after [setting up the connection](install.md#first-time-setup-for-deepseek-dsh-and-hermes). To open the Telemetry launch form, use its own **NEW AGENT** control in the [Telemetry dashboard](view-telemetry.md).

## Consult Gemini Web

After choosing Claude Code or Codex CLI, turn on `Gemini Web` in the tools row. Complete the [Gemini Web setup (Japanese)](https://github.com/kame447/orrery-telemetry/blob/master/integrations/gemini_web/README.md) and sign in to Google in its dedicated browser first. This gives the launched agent an MCP tool for asking Gemini Web; it does not launch Gemini itself as a coding agent.

If setup is missing, the launch error is shown and the draft is retained. The selection survives reopening the draft and resets when you change the model provider or harness. Running agents are not changed.

[日本語](../start-an-agent.md) · [Cockpit map](cockpit-map.md) · [New agent settings](usage.md#new-agent)
