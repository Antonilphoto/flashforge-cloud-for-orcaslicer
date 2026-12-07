# Build notes

Runtime packages include all native dependencies. Development requires Xcode command line tools.

Native units

- FlashNetwork.v021.cpp and CloudProfile.v025.mm, with the local includes under native.
- DirectCloud.v053.mm.
- Paho synchronous TLS client (MQTTClient.c and SSLSocket.c) plus common sources under third_party/paho.
- OpenSSL 4.x libraries.

All packaged project libraries are compiled for arm64 with a macOS 26.0 deployment target. Retain @rpath library IDs and @loader_path search paths. The package must have no /opt/homebrew dependencies.

Compile the Swift installer with swiftc -target arm64-apple-macos26.0 installer/InstallFlashforge.swift -o InstallFlashforge.

An installer bundle needs Contents/Resources/Plugin/FlashforgeCloud.py, five dylibs under Plugin/DirectCloud, and Contents/Resources/Profile.json.

The existing dependency sources and installer are included for review. A complete build script and reproducible OpenSSL build are pending. Do not treat this directory as a reproducible public release until those steps are implemented.

Validation so far includes syntax checks, native load/signature checks, connection retry and saved-login tests, synthetic installer tests for first installation and updates, and user-confirmed live connections on two Macs. No physical print/control regression run was performed for 0.5.20.
