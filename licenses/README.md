# Component provenance

- Plugin, DirectCloud implementation and Swift installer were developed for this project by Belarus_YTV.
- native/FlashNetwork.h and protocol-facing names come from the existing local FlashNetwork integration. Their source and redistribution terms still require a provenance review before a public binary release.
- Paho MQTT C 1.3.16 is included with its Eclipse Distribution License and notices. Source was retrieved from eclipse-paho/paho.mqtt.c tag v1.3.16.
- The prototype installer bundles OpenSSL 4.0.3 ARM64 binaries originally available in a local Windscribe installation. The OpenSSL Apache-2.0 licence is included. For a reproducible public release, rebuild OpenSSL from the corresponding official source and record hashes.
- The Orca profile originated from the user's existing Creator 5 Pro setup. Review upstream profile provenance and retain required notices before public distribution.
- No third-party component is relicensed by this document.

Publication status is a draft. The component provenance items above and a reproducible dependency build remain release blockers.
