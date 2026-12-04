# trikolibanchess

Windows ve Android için Stockfish tabanlı ekran üstü (overlay) satranç analiz aracı.

## İndir (Hazır Çalıştırılabilir Dosyalar)
- **Windows (Tek Dosya):** Releases bölümünden `trikolibanchess.exe` dosyasını indirip doğrudan çalıştırın (Stockfish 19 içine gömülüdür).
- **Android (APK):** Releases bölümünden `trikolibanchess.apk` dosyasını indirip kurun (ARM64 Stockfish 19 motoru içine gömülüdür).

## Özellikler
- Şeffaf, tıklamayı arkaya geçiren ok overlay'i (`F8` ile aç/kapat)
- 8x8 ızgaralı tahta kalibrasyonu (`F9`)
- Chess.com vurguları, aynı kareye geri almalar, şah çekme parlaması ve hızlı hamleler için uyarlanmış görüntü takibi
- Çoklu varyant (MultiPV 3), değerlendirme çubuğu, tehdit oku ve etkileşimli mini tahta
- `desktop/` (Python + PyQt6 + OpenCV + Stockfish) ve `android/` (Kotlin + MediaProjection + SYSTEM_ALERT_WINDOW + ARM64 Stockfish) kaynak kodları

## Kısayollar (Windows)
- `Insert`: Tüm overlay'i (panel + oklar) gizle / aç
- `F8`: Yalnızca tahta üzerindeki okları aç / kapat
- `F9`: Tahta bölgesini seç / kalibre et
- `F10`: Yeni oyun (başlangıca sıfırla)
