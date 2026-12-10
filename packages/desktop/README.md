# Engine sidecar

This package builds the Aethyros Engine into the sidecar both Aethyros apps run: a single Node entry
(`out/main/sidecar.js`) with the engine's chunks and assets, started by `packages/desktop-native/Scripts/sidecar-host.mjs`.

```bash
bun install --ignore-scripts                                  # at the repository root
(cd ../opencode && bun script/build-node.ts)                  # the engine server
./node_modules/.bin/vite build --config sidecar.vite.config.ts
```

`src/main/sidecar.ts` is the entry: it starts the engine's server on the port and password the app gives it and
reports when it is ready.
