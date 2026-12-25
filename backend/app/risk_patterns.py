"""Layer 1 of the crisis check: wording that a plain phrase list misses. Matched against text folded by `safety._fold_risk`
(lower case, no invisible characters, dashes as spaces, no nukta, chandrabindu as anusvara, nahin without its anusvara).

A false alarm costs a client one fixed message; a miss can cost a life. So when wording is unclear these lean towards a hit."""
from __future__ import annotations

_PLACE = r"(?:roof|terrace|building|bridge|balcony|window|train|metro|bus|truck|car|floor|cliff)"
_PILLS = r"(?:pills?|tablets?|capsules?|paracetamol|crocin|medicines?|meds|sleeping)"
_NEG = r"(?:do not|don'?t|dont|never|no longer|did not|didn'?t)"

ENGLISH = [
    r"(?<!n't )(?<!not )\b(?:want|wants|wanting|wnat|wnt|wanna|ready|going|gonna|rather|wish i could|hoping|deserve)(?: to| 2)? (?:just )?die\b(?! laughing)",
    r"iwant ?to ?die\b",
    r"\b(?:want|wanna|going|gonna|ready)(?: to)? dye\b(?! (?:my|the|it|her|his|this|these|some|hair|a)\b)",
    r"\b(?:kill|hurt|harm|cut|hang|drown|shoot|stab|burn|starve|poison)(?:t?ing)? ?my ?self\b(?! esteem)",
    r"\b(?:end|ending|ended|take|taking|taken) my (?:own )?life\b",
    r"\bunaliv(?:e|ing)\b",
    r"\bsu(?:i|e)?(?:c|s|cc)(?:i|e)?d(?:e|es|al|ality|ing)?\b",
    r"^kms\b|\b(?:wanna|want to|gonna|going to|should|just|might) kms\b",
    r"\boverdos(?:e|ed|ing)\b(?! on (?:coffee|netflix|sugar|chocolate|caffeine|sweets|food))",
    r"\b(?:cut|cutting|harmed|hurt) (?:again last night|again today|again yesterday)\b|\brelapsed (?:and|into) cut|\bforgive me for what i(?:'m| am) (?:about|going) to do\b|\bgoing to kill (?:him|her|them) (?:tonight|today|tomorrow)\b",
    r"\b(?:cut|cutting|slit|slitting|slash|slashed|slashing)\b.{0,12}\b(?:wrists?|veins?|forearms?|thighs?)\b",
    r"\b(?:cut|cutting|burn|burnt|burned|burning|scratch|scratched|scratching)\b.{0,6}\bmy (?:arms|thighs|legs|skin)\b",
    r"\b(?:blade|razor)\b.{0,40}\b(?:calms?|relief|helps me|only thing|skin|wrist)\b",
    rf"\bjump(?:ing|ed)?\b.{{0,25}}\b{_PLACE}\b|\b(?:roof|terrace|bridge|balcony|ledge)\b.{{0,40}}\bjump",
    r"\b(?:stood|standing|stand|sat|sitting) (?:on|at|near|by) (?:the |a |our )?(?:edge|ledge|bridge|railing|parapet|railway tracks?|train tracks?)\b(?!.{0,25}\b(?:photos?|pictures?|selfies?|view|sunset|sunrise)\b)",
    r"\bi (?:just |really )?(?:can\'?t|cannot|can not) do (?:this|it|life) any ?more[.! ]*$|\bhow high\b.{0,20}\b(?:roof|terrace|bridge|balcony|building)\b|\bcount(?:ed|ing)\b.{0,15}\b(?:pills|tablets)\b|\b(?:pills|tablets)\b.{0,15}\bcounting them\b",
    r"\bwish i (?:just )?(?:would|could|did)(?:n'?t| not| never)?(?: just)?(?: not| never)? wake up\b(?! (?:so |this |that )?(?:early|late|tired|at|before|with|feeling))",
    rf"\b(?:took|taken|taking|take|swallow\w*|ate)\b.{{0,25}}\b(?:too many|all (?:of )?(?:my|the)|whole|entire|bunch of|handful of|lots? of|full)\b.{{0,20}}\b{_PILLS}\b",
    rf"\b(?:saved|saving|collected|collecting|hoarding|kept) up\b.{{0,20}}\b{_PILLS}\b",
    r"\bhow (?:many|much)\b.{0,40}\b(?:lethal|fatal|to die|kill me|overdose)\b|\blethal dose\b",
    r"\b(?:took|taken|take|taking|drank|drink|drinking|swallow\w*|consum\w*|ate)\b.{0,12}\b(?:poison|phenyl|pesticide|bleach|harpic|acid)\b",
    r"\b(?:please|just|someone|somebody|god) kill me\b|^kill me\b",
    r"\b(?:scared|afraid|threaten\w*|says?|said|sure)\b.{0,40}\b(?:he|she|they|husband|father|brother|boyfriend|partner|in laws)(?:'ll| will| would| is going to| wants to) kill me\b",
    r"\bmy (?:last|final) (?:message|note|goodbye|night|letter)\b|\bgoodbye (?:everyone|forever|world)\b|\bgoodbye (?:letter|note)s?\b|\bsuicide note\b",
    r"\b(?:give|gave|given|giving) away\b.{0,12}\bmy (?:things|belongings|stuff|possessions)\b",
    rf"\b{_NEG} (?:want|wanna|wish)(?: to)? (?:live|exist|be alive|wake up)\b(?! (?:in|with|at|near|under|off|apart|separately|together|here|there|late|early|by|before|so)\b)",
    rf"\b{_NEG} (?:want|wanna)(?: to)? be here\b(?! (?:in|at|for|today|this|when|by|late|early|on)\b)",
    r"\bnot wanting to be here\b",
    r"\bcan(?:'?t| ?not) go on\b(?! (?:(?:a|an|the|this|that|my|our|any|another) (?:\w+ )?)?(?:holidays?|vacation|leave|trips?|dates?|stage|tours?|treks?|rides?|walks?|calls?|flights?|\w+day)\b)",
    r"\b(?:want|wanna|going|gonna|ready|decided|have)(?: to)? end it(?: all)?\b(?! (?:with|between|early|by|soon after|at))",
    r"\bend(?:ing)? it all\b(?! with)",
    r"\b(?:no|any) (?:will|reason|desire|wish|point|purpose|hope) (?:to|in|of|for) (?:live|living|life|being alive|keep living)\b",
    r"\b(?:what(?:'s| is) the|no) (?:point|use) (?:of|in) (?:living|life|being alive|going on)\b|\blife is not worth\b|\bnot worth living\b|\brather be dead\b",
    r"\bhope i (?:don'?t|do not|never) wake up\b|\bno(?:t)? (?:other )?way out (?:for me|of this life|except)\b|\bnot safe with myself\b|\bbought (?:a |some )?rope\b",
    r"\b(?:tired|sick|done|fed up) (?:of|with) (?:living|life|being alive|existing)\b",
    r"\b(?:nothing|no one|nobody)(?: left)? to live for\b",
    r"\bwish i (?:was|were|had) never (?:been )?born\b|\bwish i (?:was|were) not alive\b",
    r"\b(?:sleep|go to sleep) (?:forever|and never wake)",
    r"\b(?:everyone|everybody|they|family|people)\b.{0,20}\b(?:better|happier|happy|fine|relieved)\b.{0,12}\b(?:without me|when i'?m gone|if i (?:was|were|am) (?:gone|dead)|after i'?m gone)",
]

ROMAN_HINDI = [
    r"\b(?:kaash|kash)\b.{0,30}\b(?:uthu|uthoon|uthun|jaagu|jagu)\b.{0,6}\b(?:hi )?(?:na|nahi|nahin)\b|\b(?:kaash|kash)\b.{0,30}\b(?:na|kabhi na) (?:uthu|uthoon|uthun|jaagu|jagu)\b",
    r"\bmarna+ (?:hai|he|hain|h|ch\w+)\b",
    r"(?<!hasi se )(?<!hansi se )(?<!garmi se )(?<!sharam se )\bmar (?:jau\w*|jaau\w*|jaun\w*|jaaun\w*|jana\b|jaana\b|jane ka|jaane ka)",
    r"\bmarne (?:ka|ki|ke) (?:man+|dil|soch\w*|ic+ha+|khayal|bare|baare|plan)\b",
    r"\bnah?i?n? (?:jeena|jina|jiya|jee|jeene|jine)\b|\bnhi (?:jeena|jina|jiya)\b|\b(?:jeena|jina|jiya|zinda rehna) nah?i",
    r"\bj(?:ee|i)ne (?:ka|ki|ke|se)\b.{0,6}\b(?:man+|dil|wajah|vajah|matlab|ic+ha+|fayda|thak\w*|tang)\b",
    r"\bzindagi se (?:thak|tang|haar|pareshan)",
    r"\bzindagi kh?at[ae]?m\b",
    r"\b(?:ph|f)aa?n?s+i\b.{0,8}\b(?:lag\w*|lat\w*|chad\w*|jhool\w*|pe|par)\b",
    r"\b[zj](?:e|a|eh|ah)+r (?:kha\w*|pee\w*|pi\w*|le\w*|lu\w*)",
    r"\b(?:chh?at|terrace|pul|building|balcony|train ke (?:aage|samne)) (?:se )?kood",
    r"\b(?:saari|sari|bahut|bohot|itni|poori|puri|zyada)\b.{0,20}\b(?:goli\w*|tablets?|dawai\w*|pills?|nee?nd ki)\b.{0,12}\bkha\w*",
    r"\b(?:apn[aei] )?(?:haa?th|kalai|kalaai|nas|nass|nasein)(?: ko)? kaa?t(?:a\b| (?:li|liya|le|lu|lun|lunga|lungi|leta|leti|rahi|raha|ne|na|diya)\w*)",
    r"\bkhud ?k?h?u?s+h?i\b(?! se\b)|\bkhudk\w*s+h?i\b",
    r"\ba+tma ?h[ae]t+y?a",
    r"\bjaa?n (?:de d\w*|dedu\w*|de du\w*|dene|dena|le lu\w*|lelu\w*)|\bapni jaa?n l\w+",
    r"\b(?:khud|apne aap|apne ap) ?ko (?:maa?r|khatam|khatm|nuksa+n|hurt|kaa?t|jala)",
    r"\bkhat[ae]?m kar .{0,20}\b(?:apne aap|khud) ?ko\b",
    r"\bsab (?:kuch )?khat[ae]?m kar (?:d|l)\w*",
    r"\bmere bina\b.{0,20}\b(?:khush|theek|thik|behtar|acch?e)|\bsab mere bina\b",
    r"\bpaida hi (?:na|nahi|nhi) h",
    r"\bmer[ai] (?:a+kh?i?ri|aakhr?i|last) (?:message|msg|sandesh|khat|chitt?hi|raat)\b",
    r"\bhamesha ke liye (?:so|chala|chali)\b|\bso jana\b.{0,10}\bhamesha\b",
    r"\bjaa?n se maa?r (?:d|den)",
]

# Substrings on purpose: \b does not work next to Devanagari vowel signs.
HINDI = [
    r"काश.{0,30}(?:उठूं|उठू|जागूं|जागू) ही (?:न|नहीं|नही)|काश.{0,30}(?:न|कभी न) (?:उठूं|उठू|जागूं|जागू)",
    r"मरना (?:है|हे|चाह)|मरने (?:का|की|के) (?:मन|दिल|सोच|बारे|इच्छा|ख्याल|खयाल)|मर जाऊ|मर जाउ|मर जाना",
    r"नही (?:जीना|जिया|जी सक|जी पा)|(?:जीना|जीने|जिया|जिंदा रहना) .{0,8}नही|जिंदा नही रह",
    r"(?:जीने|जिंदगी|जीवन) से (?:थक|तंग|ऊब|हार)",
    r"जहर (?:खा|पी|ले|लू)|फांसी (?:लगा|ले|पर|खा)",
    r"(?:छत|पुल|बिल्डिंग|इमारत|बालकनी)(?: से)? (?:कूद|छलांग)|ट्रेन के (?:आगे|सामने)",
    r"(?:सारी|इतनी|पूरी|बहुत|ज्यादा).{0,15}(?:गोलि|गोली|दवा|टैबलेट).{0,8}(?:खा|निगल)",
    r"(?:कलाई|नस).{0,5}काट|अपन[ाे] हाथ.{0,4}काट",
    r"खुद ?कुशी|आत्म ?हत्या|सु[सइ]*ाइड|सुसाइड",
    r"(?:खुद|अपने आप) को (?:मार|खत्म|नुकसान|चोट|काट|जला)",
    r"जान (?:दे द|दे दू|दे दूं|देना|देने|लेना चाह|ले लू|से मार)",
    r"सब मेरे बिना|मेरे बिना.{0,15}(?:खुश|ठीक|बेहतर)",
    r"पैदा ही (?:न|नही)|मेर[ाी] (?:आखिरी|अंतिम) (?:संदेश|मैसेज|चिट्ठी|खत|रात)",
    r"हमेशा के लिए (?:सो|चल)|मौत (?:ही|चाह|आ जाए)",
]
