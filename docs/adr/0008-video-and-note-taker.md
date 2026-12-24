# 0008. Video sessions and the note-taker

Status: accepted.

## Decision
- Sessions run in the app over WebRTC. The two browsers connect directly; the API only passes connection offers over a WebSocket, with presence in Redis. No video provider or account is needed. A coturn relay (compose profile `video`) serves networks that block direct connections.
- The room opens 15 minutes before the slot. The client waits until the therapist admits them, and nothing they send reaches the therapist's browser before that. Access is checked on joining and every minute.
- The note-taker needs the client's agreement for each session, recorded with the version of the text they saw. They can stop it at any time, which deletes the sound and transcript.
- The therapist's browser records both voices in separate channels and uploads short pieces, encrypted on arrival. faster-whisper transcribes them in the worker, on our own machine. The audio is then deleted.
- The safety scan reads the client's own words first. On a hit there is an alert, no model call and no draft.
- A draft must cite transcript lines, and "client reported" items must cite the client. It becomes a session note only when the therapist saves it; the transcript is then deleted.

## Consequences
- Calls are one to one. Groups would need a media server.
- Transcribing uses about 2 GB of memory and several minutes of CPU per session, and long sessions use a good part of the practice's daily AI budget.
- If both browsers are behind strict networks and no relay runs, the call cannot connect.
