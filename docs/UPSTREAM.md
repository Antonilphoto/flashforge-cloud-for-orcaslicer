# Integration requests for OrcaSlicer and Flashforge

These are project notes and draft requests. No upstream issue has been submitted by this project.

## OrcaSlicer

The integration is implemented using PrinterAgentBase and a Pages capability in stock OrcaSlicer 2.5.3. Cloud printing works, but the stock device screens still use Bambu-oriented presentation.

| Request | Observed problem | Desired API |
| --- | --- | --- |
| Agent-owned device panel | C5 Pro duplicates navigation next to the stock Status tab | Register an agent-specific device view in the existing monitor area |
| Per-agent visibility | Storage, Update, HMS and calibration pages can be empty or inappropriate | Hide or replace selected subpages when a particular printer agent is active |
| Toolhead representation | Four independent toolheads are represented as AMS slots | Describe toolheads and their material, temperature and active state without emulating AMS |
| Cloud storage provider | Flashforge cloud file lists work in the custom page, while stock Storage reports unsupported firmware | File list, preview, download and timelapse provider contracts for the built-in storage view |
| Per-printer resources | Camera placeholder and AMS/update resources cannot all be controlled using the inspected model JSON | Documented printer/agent-scoped resource selection |
| Device identity | Stock Update can show logical localhost bridge identity as serial number | Agent-supplied model, genuine serial number, firmware, network module and capabilities |
| Send dialog ownership | The send dialog still exposes AMS terminology | Optional agent-specific send UI with stable job/progress/cancel contracts |
| Detailed submission failures | Generic cancellation codes hide upload timeout stages | Document error categories and caller-visible error text contracts |
| Credential-manager integration | HTML autocomplete on a local plugin page did not produce system password suggestions in our test | A documented native sign-in or credential-provider bridge |

Documentation inspected

- [Pages API](https://github.com/OrcaSlicer/OrcaSlicer/wiki/pages)
- [Printer agent API](https://github.com/OrcaSlicer/OrcaSlicer/wiki/printer_agent)
- [Plugin development](https://github.com/OrcaSlicer/OrcaSlicer/wiki/plugin_development)
- [Issue 16699 — Allow printer agent plugins to skip the built in send print dialog](https://github.com/OrcaSlicer/OrcaSlicer/issues/16699)

Issue 16699 covers send-dialog ownership. It should not be cited as evidence that device-panel replacement already exists. PR 16709 was mentioned in older discussions but could not be verified during this preparation, so no support claim is made for it.

The statements above describe the inspected 2.5.3 integration. Newer API versions may offer additional hooks. Missing support in this plugin is not proof that no alternative is possible in OrcaSlicer.

## Flashforge / Flash Studio

Requested integration support

- Publish a supported Apple Silicon cloud SDK or a documented HTTP/MQTT protocol for Creator 5 Pro.
- Document access and refresh token lifetimes, account eviction between clients, and independent MQTT client identifiers.
- Provide documented, distinct network, authorization and device-offline errors.
- Document cloud file/timelapse listing, upload stages and signed URL expiration.
- Publish supported print/calibration flags and authoritative acknowledgement states.
- Document per-toolhead telemetry, genuine serial identity, firmware version and device error events.
- Provide an official developer channel for reporting interoperability problems.

[Flashforge's Orca-Flashforge source repository](https://github.com/FlashForge/Orca-Flashforge)

The project uses cloud services observed in Flashforge software. Their continued availability and compatibility are outside this project's control.
