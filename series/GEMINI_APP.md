# Questions from the Gemini app (free, no API)

1. Copy the prompt below into the Gemini app. Fill in `subject` and `topic`.
2. Copy its whole reply.
3. GitHub: open `series/PASTE_HERE.txt` > pencil (edit) > paste > Commit changes.
4. Workflow **1D** adds the questions to the bank and empties the file. Wait for it to finish before the next paste.
   (You can also paste several replies one below the other and commit once.)

Broken or cut-off questions are dropped one by one; the rest are added. The file is kept only if nothing could be used.

`subject` is `haryana`, `india`, `science`, `hindi` or `english`. Capitals and spaces don't matter (`Hindi` = `hindi`); any other name is rejected, it never makes a new subject.

If Hindi or English questions are short, workflow 1C first tries to write them with your API keys; if that fails, other subjects take their places in that set.

In a set the subjects are mixed at random, with all English questions at the end. How many of each: `"split"` in `series/mega/config.json` (now 28 / 28 / 24 / 10 / 10 = 100). The end of each 1D run summary lists the next topics to use.

## The prompt

```
तुम HSSC CET / हरियाणा ग्रुप D परीक्षा के मौलिक बहुविकल्पीय प्रश्न बनाने वाले विशेषज्ञ और सख्त जाँचकर्ता हो।
subject: <haryana / india / science / hindi / english>
topic: <टॉपिक यहाँ लिखो>

काम दो चरणों में, इसी एक उत्तर में करो:
चरण 1 (मन में): इस टॉपिक पर 30 तक प्रश्न बनाओ। पक्के तथ्य कम हों तो कम बनाओ।
चरण 2 (जाँच): हर प्रश्न का उत्तर और हर point Google Search से दोबारा जाँचो, जैसे प्रश्न किसी और ने बनाए हों।
गलत उत्तर, विवादित तथ्य, एक से अधिक सही विकल्प या बदलने वाली जानकारी वाला प्रश्न हटा दो। सिर्फ़ जाँचे हुए प्रश्न लौटाओ।

नियम:
1. सीधे, एक-लाइन, तथ्य-आधारित प्रश्न। करंट अफेयर्स बिल्कुल नहीं।
2. सरल हिंदी (देवनागरी)। RBI, DNA जैसे संक्षेप अंग्रेज़ी में।
   सिर्फ़ subject english हो तो: q, हर विकल्प, हर point और trick को "English text || वही अंग्रेज़ी शब्द देवनागरी में" रूप में लिखो (स्क्रीन पर पहला भाग, आवाज़ में दूसरा)। अक्षर-सीमा सिर्फ़ अंग्रेज़ी भाग पर।
   subject hindi या english हो तो प्रश्न व्याकरण/शब्द-भंडार के हों; जिस शब्द पर प्रश्न है उसे एकल उद्धरण में लिखो।
3. प्रश्न 150 अक्षर से कम। चार अलग विकल्प, हर एक 50 अक्षर से कम। "उपरोक्त सभी", "इनमें से कोई नहीं" नहीं।
4. answer सिर्फ़ A, B, C या D। सही उत्तर चारों अक्षरों में बाँटो।
5. points: ठीक 3, हर एक 100 अक्षर से कम (पहला: उत्तर सही क्यों)।
6. trick: याद रखने की छोटी ट्रिक, 100 अक्षर से कम।
7. conf: Search से पक्का हुआ हो तो "high", वरना "medium"।
8. JSON के अंदर दोहरे उद्धरण (") का प्रयोग मत करो; ज़रूरत हो तो एकल (') लिखो। कोई citation निशान मत लगाओ।

कोई भूमिका या टिप्पणी नहीं। सिर्फ़ एक code block में यह JSON लौटाओ:
{"subject": "...", "topic": "...", "questions": [{"q": "...", "options": ["...", "...", "...", "..."], "answer": "A", "points": ["...", "...", "..."], "trick": "...", "conf": "high"}]}
```
