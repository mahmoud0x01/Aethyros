<p align="center">
  <a href="https://aethyros.com"><img src="docs/assets/logo.png" alt="Aethyros" width="200"></a>
</p>

<h1 align="center" dir="rtl">Aethyros: وكيل ذكاء اصطناعي بمعمارية إدراكية</h1>

<p align="center" dir="rtl"><b>نموذجك نفسه + طبقة إدراكية تعمل في الخلفية = نموذجك ينجز العمل نفسه بشكل أفضل، ويتطور على مشاريعك أنت.</b></p>

<p align="center" dir="rtl">وكيل ذكاء اصطناعي يضيف قدرات إدراكية إلى نموذجك. يراقب Aethyros الجلسة، ويتدخّل حين يهمّ الأمر، ويتذكّر ما يعلّمه كل مشروع.</p>

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/mahmoud0x01/Aethyros?style=flat&logo=github&label=stars&color=D4B26A" /></a>
  <a href="https://github.com/mahmoud0x01/Aethyros/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/mahmoud0x01/Aethyros?style=flat&label=release" /></a>
  <a href="https://www.reddit.com/r/aethyros"><img alt="Reddit" src="https://img.shields.io/badge/reddit-r%2Faethyros-FF4500?style=flat&logo=reddit&logoColor=white" /></a>
  <a href="https://aethyros.com"><img alt="Website" src="https://img.shields.io/badge/website-aethyros.com-D4B26A?style=flat" /></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-16181B?style=flat" /></a>
  <img alt="Platforms" src="https://img.shields.io/badge/platforms-macOS%20%7C%20Linux-25272C?style=flat" />
</p>

<p align="center">
  <a href="README.md">English</a> |
  <a href="README.zh.md">简体中文</a> |
  <a href="README.es.md">Español</a> |
  <a href="README.ru.md">Русский</a> |
  <a href="README.ar.md">العربية</a>
</p>

<p align="center" dir="rtl">
  <a href="https://aethyros.com/#compare">
    <img src="docs/assets/session-comparison.svg" alt="يفقد معالج استيراد ملفات CSV الأصفار في بداية المعرّف. مع أي وكيل آخر، تشير أنت إلى المشكلة. أما Aethyros فيلاحظ تكرار المحاولة، ويحدّد السبب، ويوجّه العامل حتى ينجح الاختبار." width="900">
  </a>
</p>

<p align="center">
  <a href="https://aethyros.com/#demo">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/warehouse-demo.webp">
      <img src="docs/assets/warehouse-demo-zoom.webp" alt="محادثتان في Aethyros. يتعلّم Aethyros كيفية تجنّب احتساب حجز المخزون مرتين، ثم يوجّه العامل أثناء إضافة استيراد CSV لاستعادة البيانات." width="900">
    </picture>
  </a>
</p>

---

<div dir="rtl">

### ما هو

يشغّل Aethyros نموذجين على جهازك. **العامل** (worker) ينجز مهمتك بأدوات حقيقية: يقرأ الملفات ويعدّلها، وينفّذ
الأوامر، ويبحث في الويب ويجلب الصفحات، ويستخدم أي خوادم MCP تربطها به. أما **Aethyros**، عقله المدبّر، فيراقب جلسة
العامل لحظة بلحظة: يحقّق في الأعطال في الخلفية، ويراجع الخطة، ولا يتدخّل إلا بشيء متين (ملاحظة، أو توجيه، أو سؤال
لك)، ويراجع الإجابة قبل أن تصلك، ويحتفظ بما تعلّمه من الجلسة للجلسة التالية.

- **وضع Aethyros**: العامل تحت الإشراف، مع الذاكرة والتعلّم.
- **وضع Direct**: العامل وحده، حين تريد السرعة ولا شيء غيرها.

الفكرة المحورية في Aethyros هي **ثماني ذكاءات إدراكية**: عقله مبني عليها، ويستيقظ كلٌّ منها في اللحظة التي يلزم فيها أثناء عمل العامل.

---

### ثماني ذكاءات إدراكية

عقل Aethyros مبني على ثماني ذكاءات إدراكية. يستيقظ كلٌّ منها في اللحظة التي يلزم فيها أثناء عمل العامل:

| # | الذكاء | ما يفعله |
| --- | --- | --- |
| 1 | **التعرّف على الأنماط** (Pattern recognition) | يتعرّف على عطل سبق أن رآه ويستعيد إصلاحه. |
| 2 | **التجريد** (Abstraction) | يسمّي الصورة الكبيرة عند بدء المهمة، ويحوّل الجلسات المنتهية إلى مبادئ قابلة لإعادة الاستخدام. |
| 3 | **الاستدلال السببي** (Causal reasoning) | يجد السبب الجذري وراء العطل، لا العَرَض وحده. |
| 4 | **التفكير المنظومي** (Systems thinking) | يتتبّع ما يمسّه التعديل في أماكن أخرى: الآثار الجانبية، والمستدعيات المكسورة، والأعطال في الطرف التالي. |
| 5 | **ما وراء المعرفة** (Metacognition) | يلاحظ حين يتعثّر العامل أو يدور في حلقة أو ينحرف عن خطته. |
| 6 | **اليقظة المعرفية** (Epistemic vigilance) | يتحقّق من الادعاءات بالأدلة (نتائج الأدوات، الملفات) قبل أن تصلك الإجابة. |
| 7 | **المرونة الإدراكية** (Cognitive flexibility) | يغيّر الأسلوب حين يتوقف الأسلوب الحالي عن النجاح. |
| 8 | **الاستدلال الوصفي** (Metareasoning) | يقرّر ما يستحق التفكير فيه: الأولويات، وكم من الوقت والرموز (tokens) يُنفَق. |

---

### الميزات

- **جلسة حيّة**: يظهر التفكير أثناء تدفّقه مع مدته الحقيقية، وكل استدعاء لأداة بطاقةٌ تعرض مخرجاته والتغييرات،
  وخطة العامل قائمةُ مهام، وأسئلة أيٍّ من النموذجين بطاقاتٌ تجيب عنها في مكانها.
- **الأذونات كما تريد**: في وضع *Ask* (السؤال) ينتظر كل أمر وكل تعديل على ملف وكل إجراء في المتصفح موافقتك على
  بطاقته؛ وفي وضع *Full access* (الوصول الكامل) تُعتمد كلها طوال الدور. بدّل بينهما متى شئت من شريط الكتابة.
- **عقل يواكب الإيقاع**: تُسجَّل الأعطال البسيطة (صفحة أعادت 404، أو بحث بلا نتائج) دون التحقيق فيها، وتتشارك
  التحقيقات عددًا من المسارات تحدّده أنت، وتعمل حسب الأولوية، ولكلٍّ منها ميزانية من الوقت واستدعاءات الأدوات.
- **سياق تراه**: حلقة في شريط الكتابة تبيّن مقدار امتلاء المحادثة؛ ويضغطها Aethyros قبل رسالتك التالية حين تتجاوز
  النسبة التي تحدّدها، أو عند ضغطك *Compact now*.
- **الذاكرة**: تعود دروس الجلسات المنتهية (الأسباب الجذرية، والإصلاحات، وحقائق المشروع) حين تمسّ مهمةٌ لاحقة الموضوع
  نفسه، ويمكنك قراءتها وحذفها.
- **أي نموذج**: اربط مزوّدًا بمفتاح API، أو أضف أي واجهة متوافقة مع OpenAI، واختر مستوى التفكير لكل نموذج حين
  يتيحه المزوّد.
- **المرفقات**: اسحب الملفات والمجلدات والصور أو الصقها في شريط الكتابة.
- **محلي أولًا**: يعمل كل شيء على `127.0.0.1` مع قاعدة PostgreSQL مدمجة، وتبقى بياناتك في `~/.aethyros`.

---

### التثبيت

**macOS** (الإصدار 26 أو أحدث، معالج Intel؛ ويعمل على شرائح Apple عبر Rosetta 2): نزّل `Aethyros-1.0.0-macOS-x64.zip` من صفحة [Releases](https://github.com/mahmoud0x01/Aethyros/releases)، وفُكّ ضغطه وانقل `Aethyros.app` إلى مجلد التطبيقات. التطبيق غير موثَّق (notarized) بعد، لذا يحظره macOS عند أول تشغيل: افتح **إعدادات النظام ← الخصوصية والأمان** واضغط **فتح على أي حال** (Open Anyway)، أو نفّذ:

</div>

```bash
xattr -dr com.apple.quarantine /Applications/Aethyros.app
```

<div dir="rtl">

**Linux** (x86_64، مع glibc 2.39 أو أحدث: Ubuntu 24.04 وDebian 13 وFedora 40 وما بعدها): نزّل `Aethyros-1.0.0-x86_64.AppImage` من صفحة Releases ثم نفّذ:

</div>

```bash
chmod +x Aethyros-1.0.0-x86_64.AppImage && ./Aethyros-1.0.0-x86_64.AppImage
```

<div dir="rtl">

يرفق مع كل إصدار ملف `SHA256SUMS` للتحقق من التنزيل.

عند التشغيل الأول افتح **Settings** (الإعدادات)، واربط مزوّدًا بمفتاح API، ثم اختر نموذجًا من أعلى النافذة.

---

### البناء من المصدر

تحتاج إلى [Bun](https://bun.sh) 1.3.14 وNode.js 22 أو أحدث وPython 3.12. انسخ المستودع ثم نفّذ:

</div>

```bash
bun install --ignore-scripts
cd packages/opencode && bun script/build-node.ts                       # the Aethyros Engine
cd ../desktop && ./node_modules/.bin/vite build --config sidecar.vite.config.ts
```

<div dir="rtl">

**تطبيق macOS** (Xcode 26 / Swift 6.2):

</div>

```bash
cd packages/desktop-native
Scripts/package-macos.sh ~/Desktop/Aethyros.app     # builds, assembles and signs the app
```

<div dir="rtl">

**ملف AppImage للينكس** (Rust و[uv](https://docs.astral.sh/uv/) وحزم تطوير WebKitGTK):

</div>

```bash
sudo apt install libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf file
packages/desktop-linux/build.sh
```

<div dir="rtl">

**اختبارات الخدمة**:

</div>

```bash
cd packages/aethyros && uv run pytest -q tests
```

<div dir="rtl">

لمعرفة كيف تتكامل الأجزاء، راجع [دليل المطوّرين](docs/aethyros/README.md) و[البنية المعمارية](docs/aethyros/ARCHITECTURE.md).

---

### كيف يعمل

</div>

```
 You ──▶ Aethyros app ──▶ Aethyros service (Python, embedded PostgreSQL)
                                │
                                ├─▶ Worker session ──┐
                                │                    ├──▶ Aethyros Engine ──▶ your model provider
                                └─▶ Brain sessions ──┘     (tools, MCP, sessions, compaction)
```

<div dir="rtl">

| الجزء | المكان | ما يفعله |
| --- | --- | --- |
| محرّك Aethyros | `packages/opencode`، `packages/desktop` | يشغّل جلسات النماذج مع الأدوات والأذونات وخوادم MCP وضغط السياق على منفذ محلي. |
| خدمة Aethyros | `packages/aethyros` | تدير كل دور: العامل، وعدسات العقل المدبّر، والقواعد، والذاكرة والتعلّم، وتحفظ السجلّ. |
| تطبيق macOS | `packages/desktop-native` | الواجهة الأصلية بـ SwiftUI. |
| تطبيق Linux | `packages/desktop-linux` | واجهة الويب داخل نافذة Tauri، مع المضيف الذي يشغّل المحرّك والخدمة. |

---

### المجتمع

- Reddit: [r/aethyros](https://www.reddit.com/r/aethyros)
- الموقع: [aethyros.com](https://aethyros.com)
- الأعطال والأفكار: [Issues](https://github.com/mahmoud0x01/Aethyros/issues)

نرحّب بالمساهمات؛ اقرأ أولًا [CONTRIBUTING.md](CONTRIBUTING.md). وللإبلاغ عن مشكلة أمنية راجع [SECURITY.md](SECURITY.md).

---

### كن من أوائل المساهمين

وصل Aethyros إلى الإصدار 1.0، ومن ينضمّ الآن يشارك في تحديد وجهته. هناك طريقان للمشاركة:

- **افتح طلب سحب (pull request) مفيدًا**: إصلاحات، أو اختبارات جديدة، أو توثيقًا، أو ترجمات، أو عملًا على المنصات. اقرأ [CONTRIBUTING.md](CONTRIBUTING.md)، ولأي تغيير كبير ابدأ بفتح issue لنتفق على النهج أولًا.
- **انضم إلى [r/aethyros](https://www.reddit.com/r/aethyros)**: شارك أفكارك، وأبلغ عن الأعطال، واعرض جلسات ساعدك فيها Aethyros أو أعاقك، وناقش أين ينبغي أن يتجه. ويمكن أيضًا إرسال الأعطال إلى [GitHub Issues](https://github.com/mahmoud0x01/Aethyros/issues).

يظهر أوائل المساهمين هنا:

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/graphs/contributors"><img src="https://contrib.rocks/image?repo=mahmoud0x01/Aethyros" alt="Contributors" /></a>
</p>

إذا كان Aethyros مفيدًا لك، فإن [نجمة على GitHub](https://github.com/mahmoud0x01/Aethyros) تساعد الآخرين على اكتشافه.

---

### الترخيص

يُنشر Aethyros بموجب [رخصة MIT](LICENSE). ويتضمّن برمجيات من أطراف ثالثة بتراخيصها الخاصة؛ راجع
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

</div>
