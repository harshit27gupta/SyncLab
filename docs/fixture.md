# Synthetic checkout fixture

The repository includes a small Android checkout app with buggy/fixed retry flavors, a SQLite-backed synthetic server, acceptance harness and trace-driven exploration experiment. Nothing is required from a real business service.

Use JDK 21 (Android Studio bundled JDK works) and Gradle 9.4.1 with Android SDK compile platform 35:

```bash
cd android
gradle :app:assembleBuggyDebug :app:assembleFixedDebug -PstudioPort=18777
cd ..
python3 studio/server.py
```

Click **Run comparison demo** to execute clean and fault trials against both locally built APKs. Studio creates its own temporary test backend, records a real checkout journey, collects evidence and stops its dedicated emulator. For manual testing, start `python3 studio/fixture_backend.py` in a separate terminal. The fixture backend's local default port is 18779; set it in Studio; point the oracle at `/test/orders`, list key `orders`, delta 1. Upload either APK from `android/app/build/outputs/apk/`. Use **Place order**, restart app between trials, and reset the fixture backend with the documented local reset endpoint. The intentionally buggy build changes its idempotency key on retry; the fixed build keeps it stable.

The existing command-line acceptance and exploration harness expects the default proxy port 8765, so build without `-PstudioPort` when running those tests. See [Studio setup details](../studio/README.md) for commands.


Historical fixture executions are not part of the published Moe Memos evidence. Use the verifier to reproduce the fixture on your own dedicated emulator.
