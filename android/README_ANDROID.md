# Satranç Koçu Android (Chess.com Overlay)

Bu klasör, Windows'taki **Satranç Koçu Overlay** uygulamasının Android (Kotlin) karşılığıdır:
- `SYSTEM_ALERT_WINDOW` ile Chess.com Android uygulamasının **üzerinde** tıklamayı arkaya geçiren yeşil/mavi/kırmızı oklar ve sürüklenebilir mini koç kartı çizer.
- `MediaProjection` + `ImageReader` ile kalibre edilen tahta alanını izler, hamleleri (geri almalar ve şah çekme parlaması dahil) otomatik tespit eder.
- Saf Kotlin satranç kural motoru (`ChessRules.kt`) ve Türkçe koç yorumlayıcısı (`CoachFeedback.kt`) içerir.

## APK Derleme Adımları
1. Bu klasörü (`chess-coach-android`) **Android Studio** ile açın (SDK 34 + JDK 17+ gerekir).
2. Android ARM64 için derlenmiş Stockfish ikili dosyasını şu yola koyun:
   `app/src/main/jniLibs/arm64-v8a/libstockfish.so`
   *(Android 10+ güvenlik kuralları gereği çalıştırılabilir native binary'lerin `jniLibs/<abi>/lib*.so` olarak paketlenmesi gerekir.)*
3. **Build > Build Bundle(s) / APK(s) > Build APK(s)** ile APK oluşturup telefonunuza yükleyin.
4. Uygulamayı açıp:
   - **Diğer uygulamaların üzerinde göster** iznini verin,
   - **Ekran yakalama** iznini onaylayın,
   - Chess.com uygulamasını açıp koç panelinden **Tahta Seç** ile tahtayı işaretleyin.
