# MODAI Local · Yerel Ajan Orkestrasyonu

```text
███╗   ███╗ ██████╗ ██████╗  █████╗ ██╗
████╗ ████║██╔═══██╗██╔══██╗██╔══██╗██║
██╔████╔██║██║   ██║██║  ██║███████║██║
██║╚██╔╝██║██║   ██║██║  ██║██╔══██║██║
██║ ╚═╝ ██║╚██████╔╝██████╔╝██║  ██║██║
╚═╝     ╚═╝ ╚═════╝ ╚═════╝ ╚═╝  ╚═╝╚═╝
              LOCAL CODING & AGENT HARNESS
```

Terminalde proje klasörüne geçip `modai` yaz. **Model ve parametreler** menüsünden Ollama veya LM Studio modelini seç. Ajan dosyaları okuyabilir, kodu düzenleyebilir ve projenin testlerini çalıştırabilir. LM Studio ile ilk kurulum için `./setup.sh --lmstudio`, bağlantı ve araç çağrısını denemek için `modai --model 'lmstudio:MODEL_KİMLİĞİ' doctor` kullan. Model kimliklerini `modai --list-models` gösterir.

MODAI turns a local Ollama or LM Studio model into a practical coding harness that inspects the real project, edits files atomically, runs deterministic quality gates, repairs current failures in the same session, and resumes from an append-only transcript. It is designed for Apple Silicon laptops, stays local by default, and keeps the older multi-agent orchestra behind an explicit compatibility mode.

Version 5.3 keeps ordinary software tasks on the persistent **Code Virtuoso** path. Explicit Adaptive Orchestra adds useful read-only research and review around that same writer. Progress is measured by artifacts, passing gates, and verified fixes—not by how many agents spoke.

[Product site](https://wearetheartmakers.github.io/modAI/) · [We Are The Art Makers](https://wearetheartmakers.com) · [Architecture](docs/HARNESS_ARCHITECTURE.md) · [4.x migration](docs/MIGRATION_FROM_ORCHESTRATOR.md)

## Uzun projeler için yerel kullanım kılavuzu

Önce terminalde çalışacağın proje dizinine geç. Yeni bir görev için bir hata, beklenen davranış ve çalıştırılacak test belirt. Bir sonraki adıma geçmeden önce dosya farkını ve test sonucunu kontrol et.

### Sistem sağlık kontrolü

```bash
modai --list-models
modai doctor
```

İlk kurulumda LM Studio sunucusunu aç. Modeli **Model ve parametreler** menüsünden seç ve varsayılan olarak kaydet. Sağlık kontrolü gerçek bir yanıt ve araç çağrısı dener. Otomatik yükleme açıksa sunucu modeli belleğe alabilir. Bellek sınırında çalışan bir bilgisayarda aşağıdaki yönetilen denemeyi kullan.

```bash
modai --model lmstudio:google/gemma-4-e2b --low-memory --num-ctx 6144 doctor
```

### Akıllı model seçimi

```bash
modai --auto-model --allow-write "Projeyi incele ve hataları düzelt"
```

Bu komut dosya yazma izni verir. `--auto-model` kodlayıcıyı belirler. `--mode auto` ise görevin tek ajanla mı, orkestrayla mı çalışacağını seçer. İlk incelemeyi salt okunur yapmak ve sonra dar kapsamlı bir düzeltme istemek için aşağıdaki sırayı izle.

```bash
modai --no-internet --read-only "Sipariş toplamını hesaplayan fonksiyonu ve ilgili testleri bul."
modai --low-memory --num-ctx 6144 --model lmstudio:google/gemma-4-e2b \
  --auto-rollback --allow-write "pricing.py dosyasındaki yuvarlama hatasını düzelt. Testleri değiştirme ve doğrula."
```

### Proje belleği

```bash
modai --remember "Bu projede TypeScript ve React kullanıyoruz."
modai --memory
modai --graph
modai --graph pricing.py
modai --recall "yuvarlama"
```

**Kalıcı kararlar** için `--remember` kullan. **Uzun görev geçmişi** için görevi `--long-memory` ile başlat. `--low-memory` bu özelliği de açar. Kararları ve mimari özeti `--memory`, dizine alınmış geçmişten kısa alıntıları `--recall` gösterir. Aynı komutlar etkileşimli ekranda `/remember`, `/memory`, `/graph` ve `/recall` olarak da kullanılabilir.

### Performans paneli

```bash
modai --performance
modai --live
modai --list-runs
modai --inspect-run RUN_ID
```

İkinci terminali aynı proje klasöründe aç. `--live` önce çalışan görevi, yoksa son görevi seçer. `--live RUN_ID` ile belirli bir görevi izle. Panel aşamayı, modeli, turu, aracı, değişen dosyaları, doğrulamayı, bağlamı ve token tüketimini iki saniyede bir okur. Ctrl+C yalnızca izlemeyi kapatır. Çıktı dosyaya yönlendirilirse tek görüntü alınır. Panel model çağırmaz.

### 8.192 tokenlık pencereyle uzun süreli çalışma

| Kaynak | Nasıl kullanılır? |
| --- | --- |
| Aktif bağlam | Model tek istekte yalnızca kendi penceresine sığan içeriği görür. Düşük bellek modunda üst sınır 8.192, örnekte 6.144 token. |
| Oturum kaydı | Araç çıktıları ve görev adımları yerel JSONL dosyasına eklenir. Devam ederken son sıkıştırılmış bağlam ve sonraki adımlar okunur. |
| Aranabilir geçmiş | SQLite FTS5, yaklaşık 1.900 karakterlik ve 100 karakter örtüşen parçaları saklar. Yeni kayıtlar dosya konumundan başlayarak eklenir. Ek bir model veya harici veritabanı gerekmez. |
| Geri çağırma | Görev başında ve bağlam sıkıştırılınca anahtar sözcüklerle en fazla dört parça seçilir. Boş bütçeye göre en fazla 1.600 karakter aktarılır. Geçmişteki öneriler güncel dosya ve testlerle kontrol edilir. |
| Proje grafiği | Python tanımları ve yerel importlar ile JS/TS tanımları ve göreli importlar taranır. `used_by` değişiklikten etkilenebilecek dosyaları gösterir. Dinamik importlar ve özel takma adlar eksik kalabilir. Tarama en fazla 600 dosya ve 8 MB kaynakla sınırlıdır. |

Bir milyon tokenlık geçmişi **diskte aramak** mümkündür. Bu, modelin yerel bağlam sınırını büyütmez. `estimated_tokens` değeri karakter sayısının dörde bölünmesiyle tahmin edilir. Anahtar sözcük araması eş anlamlıları kaçırabilir. Uzun projelerde benzersiz özellik, dosya, fonksiyon ve hata adlarını kullan. Kritik kararları ayrıca kaydet.

Arşiv proje yolu ve gizlilik profiline göre ayrılır. Yeni görevler önceki başarılı oturumlardan yararlanır. `--recall` tamamlanmamış kayıtları da gösterir. Geçmişe yalnızca arşiv açıkken dizine alınan mesajlar eklenir. Kararlar ve arama dizini `~/.modai/projects/` altında, oturumlar ve geri alma kopyaları uygulamanın `memory/runs/` dizinindedir. Düz metin kayıtlar kod ve araç çıktılarını içerebilir. Hassas bilgi kaydetme. Ayrı projeler için ayrı dizinler kullan.

### Küçük modelle uzun bir projeyi yönetme

Örnekte bir sipariş hesabındaki hatayı ele alıyoruz. Terminali temiz bir Git deposunun kökünde aç. Örnek dosya adını ve beklenen davranışı kendi projene uyarla. Önce kararları kaydet ve planı model yüklemeden incele.

```bash
modai --remember-architecture "Para tutarları tam sayı kuruş olarak saklanır."
modai --remember-module prices.py "Ara toplam tüm kalemleri içerir. İndirimler negatif tutardır."
modai --knowledge "prices.py"
modai --plan "prices.py içindeki ara toplamı düzelt. Testleri değiştirme. Sonucu doğrula."
```

Düşük bellek için bir kodlayıcı ve tek görevle başla. Aşağıdaki komut güvenilen bir projenin testlerini çalıştırabilir. LM Studio sunucusunun açık, Gemma'nın indirilmiş ve diğer modellerin boşaltılmış olması gerekir.

```bash
modai --model lmstudio:google/gemma-4-e2b --mode solo --low-memory \
  --num-ctx 6144 --model-timeout 600 --autonomous --cycles 2 --max-hours 2 \
  --isolate --auto-rollback --allow-write \
  "prices.py içindeki ara toplamı düzelt. Üçüncü kalem de toplama katılmalı. Testleri değiştirme. Sonucu doğrula."
```

İkinci terminalde aynı proje dizininde ilerlemeyi ve sonuçları incele. `RUN_ID` yerine ekranda görünen görev kimliğini yaz.

```bash
modai --live
modai --inspect-run RUN_ID
modai --knowledge "prices.py"
modai --capabilities
```

#### Sekiz özellik nasıl birlikte çalışır?

1. **Hiyerarşik bellek.** `--remember` proje kararını, `--remember-architecture` mimari kuralı, `--remember-module` dosya veya klasör notunu kaydeder. `--knowledge` son 100 kayıtlı değişiklikten en fazla yedi günlük özeti ve ilgili modülleri gösterir. Dosya adıyla aramada eski bir eşleşme yeni ve ilgisiz kayıtlardan önce gelir. Proje kararları aynı proje yolunda paylaşılır. Modül ve mimari notları arşivin gizlilik profiline bağlıdır.
2. **Görev parçalama.** `--decompose`, `--low-memory` veya `--autonomous` ile inceleme, en çok 12 iş adımı ve son doğrulama izlenir. Türkçe ve İngilizce eylemlerle dosya adları ipucu olarak kullanılır. Açıkça oluşturulması istenen yeni dosya eksikse doğrulama başarısız olur. `changed` dosyada değişiklik olduğunu, `unconfirmed` adımın ayrıca incelenmesi gerektiğini gösterir. Doğal dildeki tüm koşulların sağlandığını anlamak için kabul testleri yaz.
3. **Başarısızlık belleği.** Uzun bellek son 500 hatalı metin eşleşmesini veya örtüşen düzenlemeyi hatırlar. Dosya içeriği ve düzenleme aynıysa tekrar engellenir. Dosya ya da istek değişince yeni deneme yapılabilir.
4. **Anlama göre arama.** LM Studio'da `text-embedding-nomic-embed-text-v1.5` indirilmişse `modai --semantic --knowledge "Oturum kaç dakika açık kalır?"` komutunu dene. Göreve de `--semantic` eklenebilir. En fazla 32 yakın tarihli karar ve onarım arasından üç aday sıralanır. Kodlayıcıya en iyi aday kısa bir ipucu olarak verilir. Arşivin tamamında kelime aramak için `--recall` kullan. Başka bir model açıksa ek model yüklenmez. Nomic yoksa normal yerel bellek kullanılır.
5. **Testlerden öğrenme.** Bir test başarısız olduğunda hata özeti ve sonraki kısa değişiklik kaydedilir. Aynı test takımı geçip görev tamamlanırsa `lessons` alanında görünür. Sonraki görevde ajan benzer örneği kontrol edebilir. Bu işlem model ağırlıklarını değiştirmez. Geçmiş bir onarımı otomatik uygulamaz.
6. **Ayrı Git kopyası.** `--isolate` temiz HEAD'in sığ yerel kopyasında çalışır. Git'in izlemediği bağımlılıklar, ortam dosyaları ve yerel ayarlar kopyalanmaz. Kaynak dizin olduğu gibi kalır. Bu bir işletim sistemi sanal alanı değildir. Testler makinenin izinleriyle çalışır. Başarılı doğrulamadan sonra ajan tarafından değiştirilen dosyalar için `changes.patch` üretilir. Kopya diskte saklanır. Testi olmayan bir projede PASS yalnızca mevcut denetimleri kapsar.
7. **Model yetenek tablosu.** `--capabilities` proje, dil ve görev türüne göre model başına en fazla 12 uygun sonucun başarı sayısını ve başarılı denemelerin medyan süresini gösterir. `--auto-model` aynı dil ve görev türünde en az iki sonuç varsa bu örneklemi genel proje geçmişine tercih eder. Yeterli ölçüm yoksa elle seçilmiş çalışan modeli korumak için `--model` kullan.
8. **Sınırlı otonom devam.** Uygulamanın internet ve bulut kullanımı kapatılır. Her tur sınırında değişmiş dosyaların içerik özeti karşılaştırılır. Yeni içerik veya geçici bellek baskısı varsa en çok `--cycles` kadar ek deneme yapılır (varsayılan 3, aralık 1–12). Baskıda MODAI kendi yüklediği modeli bırakıp 20 saniyeye kadar bekler. Süre bütçesi çağrı başına geçerlidir ve turlar arasında kontrol edilir. Devam eden model isteği veya test süre sınırını aşabilir. Yetki, model yükleme ya da tekrarlanan düzenleme hatasında sınırsız döngüye girilmez.

Etkileşimli ekranda `/plan GÖREV`, `/knowledge SORGU` ve `/capabilities` aynı bilgileri verir. Duraklamadan sonra `modai --autonomous --cycles 1 --low-memory --num-ctx 6144 --resume RUN_ID` ile kayıtlı kopyada devam edebilirsin. Başarılı görevde `--inspect-run` çıktısındaki `patch` yolunu kullan. Önce içeriği ve uygulanabilirliğini incele. Son komut özgün çalışma dizinini değiştirir.

```bash
PATCH="/tam/yol/changes.patch"
cat "$PATCH"
git apply --check "$PATCH"
git apply "$PATCH"
```

### Küçük modellerle uzun proje geçmişi ve değişiklik denetimi

#### Düşük bellekle ilk onarım

Temiz ve güvendiğin bir Git projesinde, önce ilgili dosyaları belirle. Örneğin sepet toplamı yanlış hesaplanıyorsa aşağıdaki komutlarla hangi modüllerin etkilenebileceğini, hangi testlerin bulunduğunu ve model seçimi için yeterli geçmiş olup olmadığını incele.

```bash
modai --simulate billing.py
modai --plan "Fix billing.py and receipt.py"
modai --explain-model "Fix billing.py"
```

`--simulate` yerel Python, JS ve TS içe aktarımlarını ters yönde izler. Doğrudan bağımlılar, dolaylı bağımlılar, ilgili olabilecek testler ve bulunamayan dosyalar ayrı gösterilir. Dinamik yüklemeleri, çalışma zamanı etkilerini ve tüm derleyici takma adlarını tespit edemez. `limited` tarama sınırına ulaşıldığını veya bazı dosyaların atlandığını belirtir. Tarama kaynak kodunu çalıştırmaz.

`--auto-model` aynı görev türünde ve dilde yeterli doğrulama geçmişi varsa önce ilgili dosyayı, sonra aynı alt dizini, ardından proje geçmişini dikkate alır. Her model için en az iki uygun dosya veya dizin gözlemi gerekir. Son 12 uygun sonuç kullanılır. `--explain-model` çıktısındaki `project_scope` kanıtın kaynağını, `project_results` başarı ve deneme sayısını gösterir. Bu seçim model ağırlıklarını değiştirmez. Elle belirtilen model önceliklidir.

```bash
modai --mode solo --model lmstudio:google/gemma-4-e2b \
  --low-memory --dynamic-context --num-ctx 4096 --model-timeout 720 \
  --allow-write --isolate --protect-tests --decompose \
  --acceptance billing.py:total --oracle sum \
  "billing.py içindeki total fonksiyonunu düzelt. İndirim dahil tüm kalemleri topla."
```

- **Dinamik bağlam.** `--dynamic-context` kısa salt okunur görevlerde 2.048, tek dosya onarımlarında 4.096, çok dosyalı veya yoğun görevlerde koşullar elverirse 8.192 token hedefler. Açık modelin bağlamı, kullanıcı sınırı ve bellek baskısı bu hedefi düşürebilir. 4.096 üst sınırıyla 8.192 seçilmez. Seçim görev veya devam girişiminde yenilenir. Araç çıktısı ve yanıt bütçesi her turda ayarlanır. MODAI, LM Studio'da zaten açık olan modeli farklı bir bellek boyutuyla yeniden yüklemez.
- **Hata küçültme.** Yerel kuralı olan başarısız bir kabul örneğinde listeden parçalar çıkarılır ve sayılar küçültülür. En fazla beş turda 80 aday denenir. Küçük örnek ayrı süreçte yeniden başarısız olursa girdi, beklenen sonuç, gerçek sonuç ve gözlenen son kaynak satırı kaydedilir. Bu satır hatanın kesin nedeni olmayabilir. En küçük olası örneğin bulunması garanti edilmez. Özgün kabul testleri korunur. Bu özellik proje fonksiyonunu ek kez çalıştırır. Yan etkisiz fonksiyonlarda kullan.
- **Kanıta dayalı plan.** `--decompose` ve `--low-memory` dosya hedefleri için değişiklik öncesi etki tahmini ve kontrol ölçütleri ekler. `modai --inspect-run RUN_ID` çıktısında `impact_preview`, `context_budget`, `reduced_failure` ve `work_plan` alanlarını incele. Doğrudan dosyaya bağlı kabul testi varsa ilgili adımın `evidence.status` alanı sonucu gösterir. Genel testlerin geçmesi her alt hedefin kanıtlandığı anlamına gelmez. `unconfirmed` kalan hedefleri yama üzerinde kontrol et.

#### Çelişkili proje kararları

```bash
modai --remember-module billing.py "timeout=15"
modai --remember-module billing.py "timeout=30"
modai --distill
modai --review-conflicts --model lmstudio:google/gemma-4-e2b --model-timeout 720
```

İnceleme ajanı en fazla altı açık çelişki için araç kullanmadan açıklama soruları üretir. Belleğe otomatik karar yazmaz. Örneğin 30 saniye geçerli değerse aşağıdaki sürümlü kararı kaydet.

```bash
modai --decision billing-timeout "timeout=30" --affects billing.py
modai --distill
```

Aynı kapsam ve alanda tek bir güncel karar değeriyle uyuşan çelişki `resolved` altında görünür. Eşleşmeyen notlar `conflicts` içinde kalır. Özgün kayıtlar silinmez. Geçmişten getirilen doğrulanmış kısa alıntılarda `billing@2 timeout=30` veya `billing revision 2 timeout 30` gibi açık kayıtlar bulunursa aynı anahtar ve alanın en yüksek sürümü seçilir. Aynı sürümde farklı değerler varsa ikisi de otomatik ipuçlarından çıkarılır. Bu kural arama sonuçlarıyla sınırlıdır. Kalıcı proje kararları için `--decision` kullan. `--recall` ham geçmişi de gösterir.

#### 1M token bellek dayanıklılık testi

MODAI kaynak dizininde çalıştır. Token sayımında isteğe bağlı `tokenizers` paketi ve yerel modelin `tokenizer.json` dosyası kullanılır. Yol, indirilen MLX varyantına göre değişebilir.

```bash
.venv/bin/python -m pip install 'tokenizers>=0.22,<0.24'
TOK="$HOME/.lmstudio/models/lmstudio-community/gemma-4-E2B-it-MLX-8bit/tokenizer.json"
.venv/bin/python scripts/benchmark_million.py --tokenizer "$TOK" --report /tmp/modai-raw.json
.venv/bin/python scripts/benchmark_million.py --tokenizer "$TOK" --resolved --report /tmp/modai-current.json
```

Deney geçici SQLite arşivinde 300 sentetik oturum oluşturur. Her modül için doğrulanmış iki sürüm ve doğrulanmamış bir taslak bulunur. Mesajlar özel başlangıç ve bitiş tokenları hariç tek tek sayılır. Arşiv yeniden açıldıktan sonra 100 sorgu çalıştırılır. Modele yalnızca ilgili kısa kayıtlar verilir. İlk komut iki sürümü de sunar. İkinci komut doğrulanmış sürümleri önceden ayıklar.

12 Aralık 2026 tarihli Gemma 4 E2B denemesinde 1.000.108 tokenlık arşivden 100 güncel kayıt bulundu. Sonuçlara doğrulanmamış taslak girmedi. Ham sonuçlarla model 55/100, sürüm ayıklamasıyla 100/100 doğru timeout değeri verdi. Bu ölçüm açık sürüm numaralı kayıtlar içindir. Modelin tek çağrıda bir milyon token okuyabildiğini veya serbest metindeki tüm kararları hatırlayacağını göstermez.

#### İki dosyalı depo onarım laboratuvarı

```bash
.venv/bin/python scripts/benchmark_repo.py --tasks 10 --report /tmp/modai-repairs.json
.venv/bin/python scripts/benchmark_repo.py --tasks 100 --retry --report /tmp/modai-repairs.json
```

Laboratuvar son Git sürümünden gerçek MODAI modüllerini geçici klasöre alır. Dört üretim dosyasında tanımlanan 20 kontrollü hata, 100 farklı iki dosyalı kombinasyon oluşturur. Önce hatasız kod ve her bozuk çift sınanır. Gemma verilen test ve kod satırına göre sınırlı bir sözlükten yeni değer seçer. İzin verilen değerler yerine konur ve 20 kontrol yeniden çalıştırılır. Modelin serbest metni çalıştırılmaz. Başarı için tüm kontroller geçmelidir.

`--retry` başarısız konumlardaki eski değeri gizler ve benzersiz her konum için bir kez daha öneri ister. Aynı konumun önerisi farklı çiftlerde yeniden kullanılır. İlk sonuçlar `results`, yeniden sınananlar `retested` altında tutulur. Bunlar birbirinden bağımsız 100 gerçek kullanıcı hatası değildir. Aynı raporla aynı Git sürümünde devam edebilirsin. Gerekirse güvendiğin sürümün tam SHA değerini `--revision` ile belirt. Yarım kalan yanıtlar için `--batch 2` kullan.

12 Aralık 2026 tarihinde `google/gemma-4-e2b` ve `659d515` kaynak sürümüyle yapılan bu kontrollü deneyde ilk geçişte 7/100 çift başarılı oldu. Model 200 yanıtın 170’inde hatalı değeri tekrarladı. İkinci geçişte, hatalı değer gizlendiğinde 20 konumdan 13’ü için doğru öneri geldi. İlk geçenler korunarak toplam 47/100 çift bütün kontrolleri geçti. 53 çift başarısız kaldı. Bu nedenle testten geçmeyen bir öneriyi projeye uygulama.

Mevcut dosyalardaki onarım görevlerinde keşif sınırına gelindiğinde ajan kısa bir `edit` işlemi için yönlendirilir. Eksik satırları görmek için `read` ve `grep` kullanılabilir. Salt okunur bir görev bu aşamada yazma moduna geçmez.

Yanıt uzunluk sınırında kesilirse, açıkça sayısal sabit düzenlemesi istenen görevler için ek bir kurtarma adımı vardır. Test koruması ve proje komutu izni açıkken en fazla üç Python dosyasında, dosya başına bir tam sayı değişikliği denenebilir. Model sadece satır konumu seçer. Kaynakta aranacak metni MODAI çıkarır ve yeni değerleri görevde verilen sayılarla sınırlar. Konumlar eşleşmezse düzenleme yapılmaz. Her hedefte değişiklik ve başarılı test gerekir.

Aşağıdaki örnek görevde ilk deneme çıktı sınırına takıldı. Kayıtlı oturum sürdürülürken Gemma iki konumu seçti. Üretilen yamayı temiz bir kopyaya uyguladığımızda test dosyası değişmeden 18/20 olan sonuç 20/20 oldu. Bu tek örnekte değerler görevde açıkça verildi. Bu ölçüm yukarıdaki 100 çiftlik deneyden ayrıdır.

Ajanın dosyaları kendisi okuyup yama üretmesini sınamak için ayrı bir örnek Git projesi oluştur. Hedef klasör yeni olmalı.

```bash
LAB="$(mktemp -d)/task"
.venv/bin/python scripts/benchmark_repo.py --fixture "$LAB"
cd "$LAB"
modai --low-memory --dynamic-context --mode solo --num-ctx 4096 \
  --model lmstudio:google/gemma-4-e2b --model-timeout 720 --model-max-output 512 \
  --allow-write --isolate --protect-tests \
  "Fix modai/core/budget.py and modai/core/reliability.py. The repair phase must target 1024 tokens. Each successful observation should add 10 points. Edit only the two constants, then verify. Do not change tests."
```

### Küçük modellerle hatayı kanıtlama ve kesilen işleri sürdürme

Örnek senaryoda `billing.py` içindeki `total(items)` iki kalemi doğru topluyor. Üçüncü kalem bir indirim olduğunda onu atlıyor. Var olan testler yalnızca iki kalem gönderdiği için hata gözden kaçıyor.

#### Karşı örnek üreten ajan ve otomatik kabul testleri

Güvendiğin temiz bir Git projesinde LM Studio sunucusunu aç. Makinede başka bir model çalışmıyorsa aşağıdaki komut Gemma'yı tek örnek olarak yükler.

```bash
modai --mode solo --model lmstudio:google/gemma-4-e2b \
  --low-memory --num-ctx 4096 --model-max-output 512 --model-timeout 720 \
  --isolate --allow-write --acceptance billing.py:total --oracle sum \
  --counterexamples "billing.py içindeki total fonksiyonu bütün kalemleri toplamalı. Testleri değiştirme."
```

1. MODAI seçtiğin kurala göre altı sınır örneği hazırlar. `--counterexamples` ayrı, araçsız bir yerel model çağrısıyla ek girdi ister. Modelin önerdiği sayı dizisinin biçimi denetlenir. Beklenen değeri yerel kural hesaplar.
2. Kod değişmeden önce örnekler çalışır. Koşu klasöründe `acceptance.json` saklanır. Başlangıçtaki FAIL onarılacak davranışı gösterir. Örneğin `[1, 2, 3, 4]` için sonuç 3 ise beklenen 10 değeri yazıcıya iletilir.
3. Sabit örnekler sonraki doğrulamalarda, görevi sürdürürken ve alternatif yamalar temiz kopyada sınanırken tekrar kullanılır. Yeni geçerli girdi üretilemezse işlem durur. `modai --resume RUN_ID` ile yeniden dene.
4. `modai --inspect-run RUN_ID` içindeki `initial_acceptance` ve son `verification.checks` sonuçlarını karşılaştır. `source` alanı görev örneği için `task`, yerel sınır örneği için `boundary`, model girdisi için `agent` olur.

| Kural | Beklenen Python davranışı |
| --- | --- |
| `sum` | Tek tam sayı listesinin toplamı |
| `gap` | İki tam sayı arasındaki mutlak fark |
| `sorted` | Artan sırada yeni liste |
| `reverse` | Ters sırada yeni liste |
| `unique` | İlk görülme sırasını koruyarak tekrarları kaldırma |

Daha az model çağrısı için `--counterexamples` seçeneğini çıkar. Kendi iş kuralın için `--oracle` yerine ayrı satırlarda açık girdi ve sonuçlar da verebilirsin.

```bash
modai --model lmstudio:google/gemma-4-e2b --low-memory --num-ctx 4096 \
  --isolate --allow-write --acceptance fees.py:fee \
  "fees.py içindeki ücret hesabını düzelt.
fee(0) == 0
fee(120) == 12"
```

Bu sürüm, dosyadan doğrudan içe aktarılabilen senkron Python fonksiyonlarını destekler. Açık örneklerde sabit sayılar (tam sayı), metin, mantıksal değer, None ve kısa listeler kullanılabilir. Projenin kendi kodu ayrı bir Python sürecinde 12 saniye zaman aşımıyla çalışır. Bu işlem işletim sistemi seviyesinde yalıtım sağlamaz. Güvenmediğin proje kodunu çalıştırma. Kabul örnekleri ek kontroldür, bütün olası girdileri kapsamaz.

#### Bellek güvenilirliği ve tekrarlayan hata bağlantıları

```bash
modai --trust-memory "billing.py"
modai --causes "billing.py"
modai --knowledge "billing.py"
```

Uzun bellek açıkken süit sonuçları, düzenlenen dosyaların içerik özetleri ve görevle ilişkilendirilen karar sürümleri kaydedilir. `--trust-memory` güncel kararları ve son 500 hata kaydından gelen ilgili onarımları sıralar. Güncel sürüm veya doğrulanabilen içerik eşleşmesi 35 puan, başarılı gözlem başına 10 puan (en çok 40), son doğrulamanın güncelliği en çok 25 puan getirir. Güncellik her hafta bir puan azalır. Puan sıralama içindir. Bir testin geçmesi, ilgili kararın doğruluğunu tek başına kanıtlamaz.

İçeriği değişmiş dosyanın eski onarımı en fazla 20 puan alır ve yapılandırılmış çözüm ipuçlarından çıkarılır. Ayrı kopyada çalışılmışsa yama uygulanana kadar özgün dosya farklı görünebilir. `valid: null` eski kayıt veya içerik özeti bütçesi nedeniyle eşleşmenin doğrulanamadığını belirtir. Ham oturum alıntıları yine geçmiş bilgiler içerebilir.

`--causes` benzer hata iletilerini gruplar. Koşu kimlikleri, dosyalar, geçmişte testten geçen onarımlar ve ortak kod bağımlılıkları üzerinden incelemeye nereden başlayacağını gösterir. Ortak bağımlılık yalnızca bir ipucudur. Gerçek nedeni yeniden üreterek doğrula.

#### Anlamsal kod haritası ve farklı çözüm arama

```bash
modai --code-map "tutar hesapla"
modai --semantic --code-map "calculate the shopping basket amount"
```

İlk komut isimler, açıklamalar, kısa kod parçaları ve Türkçe/İngilizce kavramlarla arama yapar. İkincisi LM Studio'daki Nomic modelini kullanarak en fazla 32 adayı anlam benzerliğine göre yeniden sıralar. Model kullanılamazsa yerel sözcük araması sürer. Sonuçta dosya, satır, sembol ve arama yöntemi görünür. Tarama Python, JS ve TS ailesiyle ve proje grafiğinin sınırlarıyla kısıtlıdır.

`--alternatives 2` veya `--alternatives 3` önceki adayların kullandığı yapıları sonraki yazıcıya bildirir. Python için yorum, biçim ve belge dizgesi farkları ayıklanarak sözdizimi ağacı karşılaştırılır. Diğer dosyalar bayt düzeyinde karşılaştırılır. Başarılı adayların aynı yapıyı tekrar ettiği saptanırsa süre elverdiğince en çok bir ek deneme yapılır. Bu yüzden iki aday isteği üç çalıştırma gerektirebilir. `comparison.json` içinde `distinct_structures` ve varsa `duplicate_of` alanlarına bak. Farklı kod yapıları aynı algoritmayı kullanabilir.

#### Kalıcı görev kuyruğu

```bash
modai --enqueue --acceptance billing.py:total --oracle sum "billing.py toplam hesabını düzelt."
modai --enqueue --independent-review "receipt.py biçimlendirme hatasını düzelt."
modai --queue
modai --queue-run 1 --allow-write --low-memory --num-ctx 4096 \
  --model lmstudio:google/gemma-4-e2b --model-timeout 720
```

Görevler proje ve gizlilik profiline göre `~/.modai/projects/` altında saklanır. `--enqueue` model yüklemez. Kabul ve inceleme ayarlarını ekleme sırasında, model ve kaynak ayarlarını çalıştırma sırasında belirt. Görev metni diskte açık yazı olarak tutulur. Gizli bilgi ekleme.

Kuyruk tek bir ön plan çalışanıyla sırayla ilerler. Her görev kendi Git kopyasını ve yamasını üretir. Önceki yama sonraki göreve otomatik uygulanmaz. Birbirine bağlı işler için önce ilk yamayı incele, uygulayıp kaydet ve sonra yeni görevi ekle. Bilgisayar yeniden başlarsa aynı `--queue-run` komutunu çalıştır. Kayıtlı koşu varsa aynı kimlikle sürdürülür. Yazma yetkisi yeniden açıkça verilir. Sistem kendiliğinden başlamaz. Duraklama, doğrulama hatası veya değişmiş HEAD kuyruğu durdurur. `modai --queue-skip GÖREV_KİMLİĞİ` bir işi dosyalarını silmeden atlar.

Etkileşimli ekranda `/queue`, `/trust-memory`, `/causes` ve `/code-map` ile sonuçları görüntüleyebilirsin.

#### Gerçek modelle kademeli kodlama deneyi

MODAI kaynak deposunda LM Studio ve `lms` ile çalıştır.

```bash
.venv/bin/python scripts/benchmark_live.py --tasks 10 --report /tmp/modai-expressions.json
.venv/bin/python scripts/benchmark_live.py --tasks 100 --report /tmp/modai-expressions.json
```

10, 25, 50 ve 100 görev eşiklerinde birikimli sonuç alınır. Aynı rapor dosyasıyla son kaydedilen gruptan sürer. Tek bir Gemma 4 E2B örneği 4.096 bağlamla en fazla on küçük Python ifade görevini bir çağrıda yanıtlar. Her ifade altı farklı girdiyle, izin verilen işlemleri yorumlayan sınırlı bir değerlendiricide sınanır. Üretilen metin Python kodu olarak çalıştırılmaz. Bu deney kod üretme doğruluğunu ve yanıt sürelerini ölçer. Tam depo onarımını ölçmek için ayrıca gerçek proje testlerini ve izole yama akışını kullan.

### Kararları izleyerek hata düzeltme

Bir hesaplama kuralı değiştiğinde hangi dosyaları ve testleri incelemek gerekir? Aşağıdaki örnekte `test_billing.py`, `billing.py` dosyasını içe aktarıyor. Örnek komutları kendi projenin dosya adlarına uyarla.

#### 1. Karar bağımlılık grafiği

```bash
modai --decision currency "Parayı tam sayı kuruş olarak sakla."
modai --decision cart "İndirimleri negatif tutar olarak toplama kat." \
  --affects billing.py --depends-on currency
modai --impact currency
```

`currency → cart → billing.py → test_billing.py` zincirini incele. Güncellemek için aynı anahtarla tekrar `--decision` çalıştır. Belirtmediğin dosya ve üst karar bağlantıları korunur. Birden fazla yol veya üst karar için ilgili seçeneği tekrarla. Döngüsel bağlantılar reddedilir. `--impact` son beş eski sürümü, alt kararları, dosyaları ve olası testleri gösterir. `limited` alanı tarama sınırlarını bildirir. Python ile JS/TS içe aktarımları statik olarak çözümlenir. Dinamik bağlantılar eksik kalabilir.

Uzun bellek açıkken görevde geçen dosyaların içe aktardığı modüllere bağlı kararlar ve bunların üst kararları da aranır. Kodlayıcının kısa bellek bölümüne ilk üç eşleşme eklenir.

#### 2. Bağımsız doğrulama ajanı

Aşağıdaki düşük bellek ayarlarıyla güvenilir bir Git projesinde tek bir hatayla başla. LM Studio sunucusunu aç ve diğer modelleri boşalt. `--isolate` için temiz bir Git deposunun kökünde olmalısın.

```bash
modai --model lmstudio:google/gemma-4-e2b --mode solo --low-memory \
  --num-ctx 6144 --model-max-output 512 --model-timeout 720 \
  --isolate --protect-tests --independent-review --auto-rollback \
  --autonomous --cycles 1 --max-hours 1 --allow-write \
  "billing.py içindeki total fonksiyonunu düzelt. İki kalemden sonraki indirimler de toplama katılmalı. Testleri değiştirme ve doğrula."
```

Proje kontrolleri geçince aynı yerel model ayrı bir konuşmada görevi, ilgili kararları, değişen dosyaları ve kontrol sonuçlarını inceler. Bağımlılık grafiğinde bulunan en fazla iki ilgili testten ilk 1.200 baytı da bağlam elverdiğince görür. Böylece örnek girdileri ve beklenen sonuçları kontrol edebilir. Yazıcının konuşmasını veya başarı iddiasını görmez. Araç kullanamaz. İkinci bir model yüklemez. Aynı model iki aşamada da benzer hatalar yapabilir. Bu nedenle kabul testleri önemlidir.

Olumsuz, eksik veya okunamayan inceleme sonucu yama teslimini durdurur. İncelemeye sığmayan değişiklikleri daha küçük görevlere böl. İnceleme için değişen metin dosyalarının tamamı gönderilir. Toplam sınır bağlama göre en çok 10.000 bayttır. Kontrol sonuçlarını `modai --inspect-run RUN_ID` ile incele. Geri alma çalıştıysa sonuçlar `rollback.failed_checks` alanındadır.

#### 3. Otomatik bellek birleştirme

```bash
modai --remember-module billing.py "rounding=half_even"
modai --distill
```

Uzun bellek yeni bir görev hazırlarken tekrarları birleştirir, adlandırılmış kararların en güncel sürümünü seçer ve tekrarlanan başarılı onarımların sayısını çıkarır. Aynı kapsamda `alan=değer` veya `alan: değer` biçimindeki farklı değerler `conflicts` altında tutulur ve normal modül/mimari ipuçlarından çıkarılır. Serbest metinde her çelişkiyi algılayamaz. Ham kayıtlar silinmez. Sık değişen kurallar için sürümlü `--decision` kullan. Etkileşimli komutlar `/impact ANAHTAR` ve `/distill` ile aynı görünümleri açar.

#### 4. Dinamik bağlam bütçesi

`--low-memory` veya `--adaptive-resources` ile inceleme sırasında geçmişe ve araç çıktılarına daha fazla yer açılır. Uygulama sırasında üretim payı artabilir. Onarım sırasında geçerli hatalar önceliklidir. Kullanıcının yanıt sınırı korunur. `modai --live` görünümünde `output`, `history` ve `tool` alanları ilgili tur için hedeflenen token bütçelerini gösterir. Karakterlerden hesaplanan değerler yaklaşıktır.

#### 5. Test bütünlüğü koruması

`--protect-tests` başlangıçta tanınan testlerin ve yaygın proje yapılandırmalarının SHA-256 özetini alır. Ajanın dosya araçları bu dosyaları değiştiremez. Kontrollerden önce ve sonra, ayrıca bağımsız incelemenin ardından bütünlük yeniden denetlenir. Koruma mevcut dosyalarla sınırlıdır. Yeni testler eklenebilir. Özel test düzenlerini ve dış süreçlerin tüm etkilerini kapsamaz. Test betikleri makinenin izinleriyle çalıştığı için yalnızca güvendiğin projelerde kullan.

#### 6. İki veya üç çözümü karşılaştırma

```bash
modai --model lmstudio:google/gemma-4-e2b --low-memory --mode solo \
  --num-ctx 6144 --model-timeout 720 --alternatives 2 --allow-write \
  "billing.py içindeki indirim hesaplamasını düzelt. Mevcut API aynı kalsın."
```

Adaylar aynı temiz Git sürümünden ayrı kopyalarda sırayla üretilir. Her aday farklı bir yaklaşım önerisi alır. Aynı çözüm birden çok kez çıkabilir. Test koruması ve dosya izolasyonu otomatik açılır. Geçerli bir proje testi, kabul testi veya tarayıcı kontrolü bulunmalıdır. Başarılı her yama başka bir temiz kopyaya uygulanır ve kontroller tekrarlanır. Geçenler arasında değişen satır sayısı, dosya sayısı ve yama boyutu sırasıyla karşılaştırılır. Sonuçtaki `selected.patch` önerilen yamadır. Kendiliğinden uygulanmaz. Son adayın klasöründeki `comparison.json` tüm sonuçları içerir. Her aday ek zaman ve disk alanı gerektirir. İlk denemede tek çözüm tercih et.

#### 7. Uyarlanabilir kaynak yönetimi

Düşük bellek modunda bu özellik otomatik çalışır. Diğer yerel çalıştırmalarda `--adaptive-resources` ile açabilirsin. Yüklemeden önce ölçülen kullanılabilir bellek düşükse bağlam hedefi düşürülür. Turlar arasında bellek, etkin takas, bağlam doluluğu ve son yanıt süresi izlenir. 90 saniyeyi aşan yanıtın ardından sonraki üretim bütçesi en çok 1.024 tokendir. Otomatik ayar, açık bir modeli tur ortasında yeniden yüklemez. Sistem ölçümleri yoksa sabit sınırlardan yararlanır. Uzun işlerde önce `modai --live`, kesintiden sonra `modai --inspect-run RUN_ID` kullan.

#### 8. Uzun proje dayanıklılık deneyi

MODAI kaynak deposunda çalıştır:

```bash
.venv/bin/python scripts/benchmark_continuity.py --tasks 1000
```

Bu tekrar üretilebilir deney, geçici bir projede 1–1.000 görev yürütür. Her 25 görevde bir üst karar yenilenir. Güncel kararın gelişi, yinelenen hatanın engellenmesi, gerçek dosya düzenlemeleri, korunan başlangıç dosyası ve ilk kaydın arşivden geri gelmesi ölçülür. Model yanıtları betikle üretilir. Bellek ölçümü yalnızca Python sürecine aittir. Gerçek model başarısını değerlendirmek için yukarıdaki Gemma görevini ve kendi proje testlerini kullan.

### Az bellekle güvenilir çalışma

- `--low-memory` LM Studio için dinamik yüklemeyi ve uzun belleği açar, uygulamanın internet araştırmasını ve bulut kullanımını kapatır. Bir yanıta en fazla 2.048 token ayrılır. Proje betiklerinin ağ erişimi işletim sistemi düzeyinde engellenmez.
- `--dynamic-load` tek başına da kullanılabilir. Yerel LM Studio sunucusu, varsayılan 1234 portu ve terminalde çalışan `lms` komutu gerekir. Model önceden indirilmiş olmalıdır. Tüm seçili modeller LM Studio kimliği kullanmalıdır. Ollama için `--long-memory --no-internet` kullan.
- MODAI kendi yüklediği modele benzersiz kimlik ve bir işlem yuvası verir. Model değişirken ve görev biterken kendi örneğini boşaltır. Dışarıdan yüklenen aynı modeli mevcut ayarlarıyla kullanabilir. Başka bir model açıksa onu kapatmadan duraklar. Model geçişi için LM Studio'da gereksiz modelleri önceden boşalt.
- `--auto-rollback` açıkken ajan, yazma, ekleme ve düzenleme araçlarıyla değiştirdiği dosyaların önceki baytlarını saklar. Proje testi veya tarayıcı denetimi geçtiğinde yeni kontrol noktası oluşur. Son doğrulama başarısız olur ve görev müdahale gerektirirse henüz doğrulanmamış değişiklikler geri alınır. İlk başarılı kontrolden önce başlangıç durumu kullanılır. Dışarıdan değişmiş bir dosya algılanırsa geri alma durur. Duraklatma sırasında dosyalar korunur.
- Geri alma dosya başına atomiktir. Testlerin, kabuk komutlarının veya diğer süreçlerin yazdıkları ve yeni klasörler kapsam dışındadır. Önceden var olan 8 MB üzerindeki dosyalar bu modda değiştirilmez. Uzun çalışmalarda ayrıca Git kontrol noktaları oluştur.

### Sorun giderme

| Belirti | İlk adım |
| --- | --- |
| Model görünmüyor | `modai --list-models` ve `lms ps` ile sunucuyu ve tam kimliği kontrol et. `modai doctor` ile yanıt ve araç desteğini dene. |
| İlk yanıt çok yavaş | LM Studio'da model durumunu ve `modai --live` ekranını kontrol et. Yanıt süresi aşılırsa `modai --model-timeout 600 --resume RUN_ID` ile sürdür. |
| Yükleme sırasında motor kapanıyor veya mimari tanınmıyor | LM Studio çalışma zamanı ile model biçiminin uyumluluğunu kontrol et. Çalıştığı doğrulanmış bir modele geçmek için `modai --model lmstudio:google/gemma-4-e2b --low-memory --num-ctx 6144 --resume RUN_ID` kullan. |
| Bellek baskısı veya takas nedeniyle durakladı | Diğer ağır uygulamaları ve kullanmadığın modelleri kapat. `modai --low-memory --num-ctx 6144 --resume RUN_ID` ile aynı görevi sürdür. Baskı sürerse daha küçük model seç. |
| Bağlam doluyor | `modai --compact RUN_ID` komutunu duraklatılmış bir görev için çalıştır. Ardından `modai --long-memory --resume RUN_ID` kullan. Dosya ve işlev adlarını belirterek işi küçük adımlara böl. |
| Test çalışmadı | `modai --inspect-run RUN_ID` içindeki kontrolleri incele. Orkestrada proje komutlarına yalnızca betikleri inceledikten sonra `--trust-project-commands` ile izin ver. |
| Geri alma durdu | Dosya farkını `git diff` ile incele. `rollback` kaydındaki dosya ve hata bilgilerini kontrol et. Dışarıdan yapılan değişikliği koru. |

## Why MODAI

- Local-first: project files and model prompts go to the local Ollama endpoint by default.
- Persistent: one coding conversation survives read → edit → test → repair cycles.
- Productive: `auto` routes normal code, bug, test, and website work directly to one coder.
- Exact: a first-class atomic `edit` tool rejects missing, ambiguous, or overlapping replacements before touching disk.
- Verifiable: project-aware tests and a real Playwright browser gate run outside the model.
- Resumable: messages, tool calls, usage, events, and verification reports are appended to `session.jsonl`.
- Controllable: steering, follow-up, abort, manual compaction, read-only mode, and explicit orchestra mode.
- Cost-safe: local tokens are metered for visibility but never limited. A budget applies only to an explicitly enabled paid cloud provider.

## Quick start on macOS

The default installer uses macOS, Python 3.10+, Ollama, and about 8 GB of free disk for the recommended M1 Pro model. For an LM Studio installation, use `./setup.sh --lmstudio` to skip Ollama setup and model downloads.

```bash
git clone https://github.com/WeAreTheArtMakers/modAI.git
cd modAI
./setup.sh
```

The installer creates the virtual environment, installs Chromium for visual tests, prepares the local model, and installs the `modai` command. Open any project directory and run:

```bash
cd /path/to/your/project
modai
```

Or start immediately with one prompt:

```bash
modai "Fix the failing tests, implement the smallest correct change, and verify it"
```

The current directory is the workspace unless `--workspace` is supplied. MODAI never needs to copy the project into its own repository.

## Use an LM Studio model

Start the local server in LM Studio and load your coding model. In any project directory, open `modai` and choose **Model ve parametreler** (Model and parameters). The picker shows the provider, whether an LM Studio model is loaded or downloaded, and the context length of each loaded instance. Use **Seçili modeli varsayılan yap** (Save selected model as default) to reuse the selection next time.

```bash
modai --list-models
modai --model 'lmstudio:YOUR_INSTANCE_ID' doctor
modai --model 'lmstudio:YOUR_INSTANCE_ID' --mode solo "Fix the failing test and verify the change"
```

Copy the full `lmstudio:…` identifier from the list. An instance can have a custom identifier. In the command screen, `/models` lists the same choices and `/model lmstudio:YOUR_INSTANCE_ID` switches the session. A downloaded model needs loading in LM Studio or just-in-time loading enabled on its server. Embedding models are excluded from the picker.

MODAI uses the local model catalog at `/api/v1/models` and chat at `/v1/chat/completions`. The default server is `http://127.0.0.1:1234`. To use a different loopback port, set `MODAI_LMSTUDIO_HOST` or `lmstudio_host` in config.json. For authenticated servers, set `LM_API_TOKEN` in the environment. Reasoning mode, load context and idle unloading are controlled by LM Studio. The coding harness caps its configured context at the reported size of a loaded instance. [LM Studio model catalog](https://lmstudio.ai/docs/developer/rest/list) · [Chat completions](https://lmstudio.ai/docs/developer/openai-compat/chat-completions)

## Yerel modelleri aynı kodlama görevinde karşılaştırma

Depo kökünde aşağıdaki komutu çalıştır. Model adlarını `modai --list-models` çıktısından al. Aynı komutta Ollama ve LM Studio kimlikleri kullanılabilir.

```bash
.venv/bin/python scripts/benchmark_models.py --python-repair \
  --model 'lmstudio:MODEL_A' --model 'lmstudio:MODEL_B' --repeat 3

# Gemma 4 E2B ile üç görevi sırayla çalıştır
modai --model lmstudio:google/gemma-4-e2b doctor
.venv/bin/python scripts/benchmark_models.py --scenario all --model lmstudio:google/gemma-4-e2b
```

Her deneme yeni bir geçici klasörde başlar. Tek görev için `--scenario repair`, `--scenario multi` veya `--scenario compat` kullan. Eski `--python-repair` seçeneği de ilk görevi çalıştırır.

| Görev | Bağımsız kabul ölçütü |
| --- | --- |
| Hata onarımı | Yalnızca kesişen aralıkları birleştirir, girdi listesini korur. |
| Çok dosyalı değişiklik | Fiş çıktısı toplamı ikinci modüldeki fonksiyondan alır. Kontrol, fonksiyonu farklı bir değer döndürecek şekilde değiştirerek bağlantıyı sınar. |
| Geriye uyumluluk | Yeni parametre yalnızca adıyla verilebilir. Eski çağrılar ve varsayılan sonuç korunur. |

Başarı için oturum tamamlanmalı, proje testleri ve bağımsız kontroller geçmeli, özgün test dosyası korunmalı ve kapsam dışında dosya eklenmemelidir. İnternet ve bulut kapalıdır. **Model ve parametreler** menüsünde modelin üzerine gel veya `modai --list-models` çalıştır. Her model kimliği ve görev için son grubun özeti `~/.modai/benchmarks/` altında saklanır. Başarı oranından sonraki sayılar başarılı denemelerin medyan süresi ve token tüketimidir.

Terminalde yolu gösterilen `summary.json` her model için başarı sayısını, toplam denemeyi ve başarılı denemelerin medyan süresini, ilk dosya değişikliğine kadar geçen süreyi ve yerel token kullanımını içerir. Modelleri seçerken önce kaç denemenin geçtiğine bak. Tek başarılı koşudan genel bir hız sıralaması çıkarmak için yeterli veri elde edilmez.

## Yerel ajan orkestrasyonu

Proje klasöründe `modai` yazıp **Model ve parametreler** menüsünü aç. Otomatik seçimi, yedek kodlayıcıyı ve bağımsız incelemeyi ayrı ayrı açabilirsin. **Seçili modeli varsayılan yap** bu tercihleri de yerel config.json dosyasına kaydeder. Önce tek modelle başlamak için aşağıdaki komutu kullan.

```bash
modai --model lmstudio:google/gemma-4-e2b --no-internet --allow-write "Hatalı toplam hesabını düzelt ve test et"
modai --remember "Fiyatlar kuruş cinsinden tam sayı tutulur."
modai --memory
modai --auto-model --no-internet --allow-write "pricing.py içindeki hesap hatasını düzelt"
modai --performance
```

### Kodlayıcı ve inceleme modeli

`--auto-model` görev metninden geriye uyumluluk, çok dosyalı değişiklik veya hata onarımı türünü tahmin eder. Aynı proje ve görev türünde model başına son 12 uygun sonucu kullanır. Başarılı proje testleri veya tarayıcı kontrolleri ve tamamlanma durumu birlikte değerlendirilir. Salt okunur, bulutlu, yedek modele geçmiş veya bağımsız incelemeli görevler tek model puanına katılmaz. Son karşılaştırma grubunun ağırlığı en fazla altı deneme, her proje sonucunun ağırlığı iki denemedir. Eşitlikte kanıt miktarı, ardından medyan süre kullanılır. Karşılaştırma başarısı bulunmayan bir model için en az iki proje sonucu ve en az bir başarı gerekir. Uygun başarılı ölçüm yoksa seçili modeli korur. Elle verilen `--model` önceliklidir. Ölçümler donanım veya yükleme ayarları değişince eskir. Karşılaştırmayı aynı koşullarda tekrarla.

Otomatik seçimde ikinci başarılı model varsa yedek olur. Elle de yedek belirleyebilirsin. Tekrarlanan boş veya hatalı araç yanıtları, geçici bağlantı denemelerinin tükenmesi ya da başarısız onarım sınırı sonrasında en fazla bir kez aynı oturumdan devam edilir. Dosyalar, izinler ve toplam token sayısı korunur. Duraklatma veya proje komutu izninin eksikliği model değişimini tetiklemez. `modai --inspect-run RUN_ID` çıktısındaki `model_plan` alanında seçim ve geçiş nedeni görünür.

```bash
# MODEL_B ve MODEL_C yerine --list-models çıktısındaki farklı kimlikleri yaz.
modai --model lmstudio:google/gemma-4-e2b --fallback-model lmstudio:MODEL_B \
  --review-model lmstudio:MODEL_C --no-internet --allow-write --trust-project-commands \
  "Hesap hatasını düzelt, mevcut API'yi koru ve test et"
```

Yazma izni verilen görevlerde `--review-model` orkestrayı etkinleştirir. İnceleme için kodlayıcılardan farklı bir model kimliği gerekir. İnceleyici yalnızca değişen dosyalardan sınırlı alıntılar ve doğrulama özeti alır. Araç kullanamaz. Engelleyici bulgu varsa kodlayıcıya bir onarım hakkı verilir ve inceleme tekrarlanır. Proje testlerini orkestrada çalıştırmak için yalnızca güvendiğin projelerde `--trust-project-commands` kullan. Modeller sırayla çağrılır. Sunucu birden fazla modeli bellekte tutabilir. 16 GB makinelerde LM Studio yükleme ve boşaltma ayarlarını kontrol et.

### Bağlam, kalite ve performans

- **Proje belleği** klasörün tam yoluna göre ayrılır. `/remember` ile eklenen son 20 karar yerel `~/.modai/projects/` dizininde tutulur. Yeni görevlerde en yeni beş karar, ana dizinler, bağımlılık adları ve son üç doğrulanmış değişikliğin dosya adları sınırlı uzunlukta kullanılır. `/memory` bu bağlamı gösterir. Kararlara gizli bilgi yazma.
- **Bağlam yönetimi** dosya listesinde görevde geçen yolları öne alır. Uzun oturumlar sıkıştırılırken asıl görev, kabul ölçütleri, son yönlendirme ve son hata korunur.
- **Python denetimi** değişen ve en fazla 512.000 bayt olan Python dosyalarında sözdizimini ve aynı kapsamda yinelenen dekoratörsüz fonksiyonları denetler. Bunlar testler geçse bile onarım gerektirir. Olası kullanılmayan importlar, ulaşılamayan satırlar ve dosya kapsamı uyarıları tek başına teslimi engellemez.
- **Görsel denetim** statik site kontrolleri geçtikten sonra mobil ve masaüstü ekran görüntülerini görsel destekli yerel modele gönderir. Aynı görüntü için sonuç tekrar kullanılır. Değişen görüntüler en fazla iki kez incelenir. Somut kusurlar onarıma döner. Görsel model veya geçerli yanıt yoksa sonuç `UNAVAILABLE` olur. Bu durumda tarayıcı testleri kendi sonuçlarını korur.
- **Performans** menüden veya `/performance` ile açılır. En yeni 250 oturum dizininde bu projeye ait tamamlanan ve dikkat gerektiren görevler taranır. Başarı için hem tamamlanma hem doğrulama gerekir. Süre görev medyanı, token sayısı yerel toplamdır. RAM bilgisi sistemin o anki ölçümüdür. Yedek ve inceleme modelleri ayrı kombinasyonlar olarak gösterilir.

## The default working loop

```text
prompt → deterministic route → persistent Code Virtuoso
       → inspect → precise edit/write → focused test
       → project verification → exact repair feedback
       → PASS or resumable needs_attention
```

There is no planner call or debate round on the normal software path. If a model rereads without changing evidence, the no-progress guard asks for a concrete smallest edit. If a response is truncated while it contains tool calls, none of those calls are executed.

## Modes

```bash
modai --mode auto "task"       # default; strongly favors the solo coder
modai --mode solo "task"       # always one persistent coding session
modai --mode orchestra "task"  # staged Adaptive Orchestra
modai --full-orchestra "task"  # legacy 4.x planner/persona engine
```

`orchestra` runs **Research → Code → Verify → Review → one optional repair → Final Verify**. Research has bounded read-only project/public-source tools; Code Virtuoso is the sole workspace writer in its existing persistent session. Verification uses current deterministic tests and browser gates without an extra model call. The independent local reviewer gets bounded excerpts of changed files and actual check results, with no tools. An invalid reviewer response gets at most one local retry; two invalid responses yield `needs_attention`, never an invented PASS. A blocking finding returns to the same coder for at most one review-driven repair cycle. `--full-orchestra` preserves the older 4.x planner/persona workflow.

The staged pipeline schedules local generations sequentially (concurrency **1**). This does not control other Ollama clients or guarantee that a model fits in memory. Research and review use the selected model by default. An explicit reviewer or fallback can trigger server-side loading of another installed model. The local reviewer requests non-streaming JSON Schema output when Ollama supports it, then validates file references and findings; unsupported formatting gets only one bounded plain-JSON fallback. `auto` still prefers `solo` for simple work.

## Coding tools

The 5.x model-facing surface is intentionally small:

| Tool | Purpose | Safety |
|---|---|---|
| `read` | Read a targeted, numbered line range | Bounded output |
| `grep` | Search project text with ripgrep | Bounded matches |
| `find` | Find paths by glob | Workspace confined |
| `ls` | Show a shallow project tree | Ignores generated/vendor trees |
| `edit` | Apply exact replacements | Unique, non-overlapping, atomic |
| `write` | Create or replace a text file | Atomic replacement |
| `bash` | Run test/build/read commands | Argument array; no shell interpolation |
| `git` | Inspect status/diff/history | Mutating subcommands rejected |
| `web_search` | Search public evidence | Network toggle and bounded results |
| `fetch_url` | Read one public source | HTTP(S), SSRF protection, bounded text |
| `delegate` | Gather independent evidence | Explicit orchestra mode; read-only and bounded |

Full command output is written under the run’s `logs/` directory. The model sees a compact result so a verbose build cannot consume the whole context window.

## Sessions and control

Every 5.x run has a `state.json` summary and an append-only `session.jsonl` transcript under `memory/runs/<RUN_ID>/`.

Adaptive Orchestra additionally writes `tasks.sqlite3` in that run directory. The database stores six stable stage IDs, dependencies, role permissions, bounded summaries, artifact hashes and verification checkpoints; it does **not** copy complete conversations. `session.jsonl` remains authoritative, and the index can be rebuilt from completed stage records after an interruption. On resume, completed research and code stages are not blindly rerun. A changed output is reverified and rereviewed; a missing output yields `needs_attention`. When an explicitly referenced local README changes its supported acceptance requirements, the coder and reviewer receive the updated checklist. Even a previously completed run rechecks the final gate against current files. Both transcript and index are private run data—protect the workspace and backups accordingly.

```bash
modai --list-runs
modai --session RUN_ID
modai --resume RUN_ID
modai --compact RUN_ID
modai --inspect-run RUN_ID    # model, changed paths, usage and latest verification checks
```

Inside the command screen:

```text
/new TASK                start a new persistent coding session
/session [RUN_ID]        show status, usage, files, and latest gates
/resume [RUN_ID]         continue the same conversation and repository state
/compact [RUN_ID]        preserve objective/recent tool pairs in a smaller context
/runs                    list recent sessions
```

The internal session API also supports FIFO `steer(...)`, FIFO `follow_up(...)`, and `abort()` controls. They are consumed only at safe model-turn boundaries—never halfway through a filesystem mutation.

## Command reference

### Task and workspace

```bash
modai "TASK"
modai --workspace /absolute/project/path "TASK"
modai --read-only "Review this repository and report defects"
modai --allow-write --resume RUN_ID
```

### Model and context

```bash
modai --list-models
modai --recommend-model
modai --model qwen3.5:9b "TASK"
modai --num-ctx 8192 "TASK"
modai --num-ctx 16384 "TASK"
```

On a 16 GB machine, start with a small model and one inference slot. Try 6,144 or 8,192 tokens with local history search. Increase context only after checking available memory and running the same verification task.

### Harness and repair

```bash
modai --mode auto "TASK"
modai --mode solo "TASK"
modai --mode orchestra "TASK"
modai --mode orchestra --resource-profile fast "TASK"
modai --mode orchestra --resource-profile balanced --num-ctx 16384 "TASK"
modai --mode orchestra --resource-profile extended "TASK"
modai --mode orchestra --trust-project-commands "TASK"
modai --repair-rounds 4 "TASK"
modai --invalid-tool-limit 2 "TASK"   # stop after repeated malformed mutation calls (1-5)
modai --max-tool-rounds 12 "TASK"       # legacy compatibility setting
modai --max-hours 24 "TASK"             # legacy engine active-time guard
```

Run these commands **inside your real project directory**, or add `--workspace "$PWD"` there. Paths such as `/path/to/project` in examples are placeholders, not directories MODAI creates for you. An explicit `--workspace` must already exist; an invalid path produces a short error without a Python traceback.

Malformed native tool arguments receive a bounded schema diagnostic; repeated invalid file mutations stop with `NEEDS_ATTENTION` and preserve the checkpoint. A noninteractive failed run exits nonzero. Model-written claims of success never override deterministic artifact and quality gates.

Adaptive Orchestra defaults to `balanced`: context stays at 8192 unless measured memory headroom supports the requested 16384. `fast` caps at 8192. `extended` may allow up to 32768 only with at least 24 GB total memory and measured headroom; it will **not** activate a larger context on an M1 Pro 16 GB. These are conservative context targets, not measured KV-cache allocations. When telemetry is unavailable MODAI stays at 8192. On macOS it pauses before a new model call below 12% reported free memory, or below 25% with at least 64 recent swap-out pages per second. Allocated swap alone is reported but does not trigger a pause. The TUI orchestration profile also exposes these settings.

In staged mode, discovered project test/build scripts are **not** run by default; that is a truthful failed verification gate, not a skipped PASS. Review scripts in a trusted workspace before enabling `--trust-project-commands` or `MODAI_TRUST_PROJECT_COMMANDS=true`. This permission flag is not OS isolation: use a separate account/container for untrusted code. SOLO/AUTO keep their pre-5.3 project-command behavior for compatibility.

### Network and cloud

```bash
modai --no-internet "TASK"
modai --allow-cloud "Public research task"
```

Cloud is off by default. Configure OpenAI, Anthropic, Google, or Groq interactively with `/cloud setup`, then opt in per task with `--allow-cloud` or `/hybrid TASK`. In orchestra mode, only the bounded read-only research delegate can use that cloud runtime; the coder and reviewer remain local. Internet must also be enabled. Cloud research receives the original user task and public-web-only tools, not project-file excerpts. Only opt in when that original task is safe to send. Groq uses its OpenAI-compatible chat-completions API; set `GROQ_API_KEY` in the environment or use the macOS Keychain setup. No provider is a paid fallback for a local failure. Prompts containing obvious secrets disable cloud routing. The cloud token budget is a paid-provider cost guard only:

```bash
modai --cloud-token-budget 1000000 --allow-cloud "TASK"
```

Local Ollama usage has no token ceiling. When a cloud budget is reached, MODAI asks whether to add more tokens or pause; it does not pretend the unfinished task completed.

Privacy profiles: `MODAI_PRIVACY_PROFILE=guarded` is the default and blocks common credential files (including `.env`, private keys, and cloud credential folders) in model-facing file tools. `strict` blocks additional hidden and secret-named paths. `legacy` is an explicit compatibility override. Direct user-controlled file operations are distinct from model tool calls. Auxiliary command logs are scrubbed and run/session files are private (`0700` directories, `0600` files on POSIX); canonical session transcripts retain content so resume works. Keep run directories private and encrypted at rest if necessary.

These controls are **not an OS sandbox**: model-initiated project scripts/tests may still read files or environment variables under your user account. Use a separate OS account/container and a sanitized workspace for untrusted repositories. A user prompt can itself contain private context; only opt into cloud for a public research task. Cloud delegates get the original task rather than model-authored file excerpts, and their tools are restricted to public web research. Cloud main-coder access remains disabled pending a separate data-scope permission design.

The new `ToolGateway` is a deny-by-default capability/approval boundary for future MCP adapters and has a mocked read-only test. It does **not** start external servers, implement MCP transport, or grant third-party account mutations in this release.

Optional `cloud_billing_tier` (`unknown`, `free`, `paid`) records your account classification; it is not inferred from provider name. `cloud_input_usd_per_million` and `cloud_output_usd_per_million` are separate user-supplied rates. Without both, estimated USD cost is **unknown**, never zero. `cloud_usd_limit` requires both prices; the current guard pauses after the recorded request reaches the limit, so one in-flight request can exceed it. Token budgets remain the primary bound. Rate limits are surfaced with a safe error category and `Retry-After` when available; MODAI does not automatically retry paid requests.

### Interface and diagnostics

```bash
modai --language tr
modai --language en
modai --verbose "TASK"
modai --no-color
modai --version
```

## Command-screen reference

```text
/help                    command help
/menu                    return to the arrow-key home screen
/model MODEL             select the local model
/workspace PATH          select the project directory
/internet on|off         toggle research network tools
/profile fast|balanced|deep|marathon
/set num_ctx 16384
/set temperature 0.2
/set repair_rounds 4
/set cloud_token_budget 1000000
/cloud setup|off
/hybrid TASK
/language tr|en
/agents                  show the legacy specialist catalog
/clear
/exit
```

Profiles mainly affect the legacy orchestra. The 5.x harness deliberately avoids manufacturing more work for a simple task.

## Quality gates

When a build task explicitly references a permitted local README.md, MODAI extracts a bounded acceptance checklist with the source of each supported requirement. For static pages, the separate requirement_coverage gate checks rendered DOM and mobile/desktop behavior: semantic landmarks, usable navigation targets, requested card count/layout, reachable CTA, embedded CSS, external asset restrictions and responsive overflow. A page that merely loads in Chromium cannot satisfy missing user-requested features. The checklist is task evidence, never executable README policy; unrelated minimal HTML tasks keep their existing gates. Visual design is reported as UNAVAILABLE unless a capable independent vision review actually runs. That status does not certify premium aesthetics or turn concrete requirement failures into PASS. For a human aesthetic check, inspect the optional mobile/landscape/tablet/desktop screenshots under the workspace's .modai/browser directory.

### 5.2 focused phases, direct verification and visual calibration

The persistent coder now has separately tested model recovery, bootstrap, tool-selection,
skill and verification phases. Empty static projects get a smaller initial tool surface
and a compact first-artifact target; existing repositories retain normal editing access.
First-artifact latency is recorded by model rather than hidden behind an agent count.

Project checks are derived directly from actual files: Python tests, Node package scripts
and package-manager lockfiles, Go modules and Rust manifests. A JS `tests/` directory
does not trigger pytest. The `verify` tool runs those checks directly and returns compact
repair evidence. Static-browser gates exercise anchor clicks and hidden navigation;
production landing tasks also check measurable solid-background text contrast.

```bash
# Real local coding benchmark (isolated temporary workspace)
.venv/bin/python tests/benchmark_local.py --model studiobrn/modHacker:latest --no-visual-review
# Deterministic visual examples + broken negative control, no model/network
.venv/bin/python scripts/benchmark_visual.py
# Inspect your own rendered page; report + four screenshots
.venv/bin/python scripts/benchmark_visual.py --workspace /path/to/site
# Compare installed local models, sequentially (no extra model memory pressure)
.venv/bin/python scripts/benchmark_models.py --model MODEL_A --model MODEL_B --repeat 3
```

Calibration distinguishes objective issues from subjective design. Gradients, images,
transparent text and unsupported color spaces may be unmeasured; a clean heuristic result
is not a full WCAG or premium-design certification. See [reviewed skill sources](docs/SKILL_SOURCES.md)
and [phase architecture](docs/HARNESS_ARCHITECTURE.md).

### Reliability and domain skills

The Code Virtuoso now loads up to two domain skills for obvious tasks without a planning request. A landing page uses `landing-page-design` and `frontend-engineering` in the same SOLO session. Nine curated skills cover frontend, Python, debugging, web research, Web3, finance, accessibility and security. See [Skills guide](docs/SKILLS.md).

```bash
modai doctor
modai --model studiobrn/modHacker:latest doctor
modai --skills
modai --skill repo-debugging "Fix the current failing test"
modai --trust-project-skills "Build this project"
```

`doctor` performs real streaming and native tool smoke tests; it does not merely check installed packages. It distinguishes runtime failures from harness failures and prints the actual Python environment. Explicit top-level `think=False` is preserved. Local templates that require a single initial system message receive normalized project/skill instructions.

The production CLI accepts a complete model write up to 16,000 characters. The low-level registry retains a configurable 4,000-character compatibility mode for staged workflows. An error or non-zero command exit is never displayed as successful execution. Actual changed files, tool paths/commands, failure details and visible generation progress are shown in the terminal; `d` toggles details without printing into the spinner line.

Timeout retries preserve the session and files. Empty visible responses get one reduced-context retry, and bounded truncated-write recovery remains available. Technical PASS never replaces the user's requested implementation. Resume preserves cumulative token counts and verification sequence. Cloud delegates cannot read local files or test logs.

Update an existing checkout without recreating your selected model:

```bash
git pull --ff-only
.venv/bin/python -m pip install -r requirements.txt
modai --version
modai doctor
```

The installed command points at `run.sh`, which selects its own virtual environment. A full `./setup.sh` is needed for a fresh installation; routine source updates do not require downloading/rebuilding the model.

Current measured local performance and known limitations are recorded in [Harness audit](docs/HARNESS_AUDIT.md). These are measured examples, not speed or design-quality guarantees.

MODAI extracts an artifact contract from explicit filenames in the prompt. A task naming `index.html`, `styles.css`, and `app.js` cannot complete while one is missing or empty.

For static sites it also runs:

- local asset reference checks;
- HTML structure, viewport, duplicate IDs, image `alt`, CSS brace, and JavaScript syntax checks;
- Playwright Chromium at mobile, landscape, tablet, and desktop sizes;
- horizontal overflow, visible content, broken anchors/local navigation, console errors, runtime exceptions, and menu-toggle checks;
- screenshots under the target site’s `.modai/browser/` directory.

For detected Python and Node projects, SOLO/AUTO run available pytest and package scripts (`test`, `lint`, `build`) with bounded logs. In Adaptive Orchestra these scripts require `--trust-project-commands` after inspection; otherwise verification reports an explicit failure. A failed gate is injected back into the same coding conversation as exact current evidence.

## Privacy and permissions

- The default endpoint is `127.0.0.1`; remote Ollama hosts are rejected by configuration validation.
- Paths are resolved inside the selected workspace.
- Shell strings are not evaluated. `bash` receives an argument array.
- Destructive commands and mutating Git operations are denied.
- Read-only sessions do not advertise `write` or `edit` schemas.
- Product, UX, project, operations, growth, and integrator roles are read-only in legacy mode; the coder is the default mutator.
- Paid cloud access requires provider setup and explicit per-task consent.

Review changes before committing them. MODAI intentionally does not commit or push the target project for the model.

## Configuration

`config.example.json` documents all supported values. Harness-focused defaults:

```json
{
  "model": "mod-agent:latest",
  "workspace": ".",
  "context_size": 8192,
  "temperature": 0.25,
  "harness_mode": "auto",
  "orchestra_resource_profile": "balanced",
  "trust_project_commands": false,
  "harness_max_turns": 80,
  "compaction_reserve_tokens": 2048,
  "repair_rounds": 4,
  "cloud_enabled": false,
  "max_total_tokens": 500000
}
```

Older keys remain readable. `max_total_tokens` is retained as the storage/CLI compatibility name for the **cloud-only** budget. See [Migration from Orchestrator](docs/MIGRATION_FROM_ORCHESTRATOR.md).

## Development and verification

```bash
./setup.sh
.venv/bin/python -m pytest -q
```

The deterministic suite uses a scripted fake runtime and covers the persistent loop, native tools, atomic edits, truncated responses, no-progress recovery, resume, compaction, queues, permissions, routing, latest validation evidence, a real landing-page browser E2E fixture, a repair fixture, and legacy orchestra regression. Version 5.3 adds staged-orchestra, one-writer, read-only review, JSONL index recovery, scheduler pressure/FIFO, mocked gateway and Chromium fixture tests. A short real-model smoke proves local Ollama transport and scheduling only; it is not a guarantee that every model/task will finish on 16 GB.

Pull requests run the same Python regression suite on GitHub Actions with Chromium installed. The workflow is a separate CI environment, not an Ollama or Apple Silicon benchmark; check the PR status before treating it as passed.

Run the optional local-model benchmark:

```bash
.venv/bin/python tests/benchmark_local.py \
  --task "Create a responsive static landing page and verify it"
```

Useful measurements are wall-clock time, model calls before first mutation, total calls, files changed, gate sequence, input/output tokens, and verified artifacts per 10k tokens.

## Architecture reference

The persistent loop and session boundaries were designed after studying the MIT-licensed [`earendil-works/pi`](https://github.com/earendil-works/pi) agent and coding-agent packages. MODAI is an independent Python/Ollama implementation, not a port. It adopts the architectural lessons—stable loop, safe steering boundaries, complete tool pairs, append-only sessions, bounded outputs—and preserves MODAI’s local-first, bilingual, terminal-native product identity.

## Credits

Built by We Are The Art Makers. [Project website](https://wearetheartmakers.com) · [Third-party notices](THIRD_PARTY_NOTICES.md)
