### Fixed

- The button beside `Not confirmed` no longer sends the prompt again. It could reach another agent when the first terminal had closed. **Back to draft** now keeps the text, references and attachments in the composer, and only a normal Send sends them.
- The notice names the agents that may already have the prompt. A late acceptance removes that agent from the notice, and clears the composer only if the draft is still exactly what was sent.
- Sending a reference to several agents now stops when the quoted agent is one of them and its conversation has changed, as it already did for one recipient.
