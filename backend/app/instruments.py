"""Screening questionnaires that are free to use. The wording is the published English wording; these are validated tools, so
the text must not be paraphrased, and a language is only added from a validated translation.

PHQ-9 and GAD-7: developed by Drs Spitzer, Williams, Kroenke and colleagues; no permission required to reproduce or use.
DASS-21: Lovibond & Lovibond (1995), public domain. K10: Kessler et al. (2002), free to use.
PCL-5: US National Center for PTSD (2013), public domain.

A result is a score range for a therapist to interpret. It is never a diagnosis, and the app never words it as one."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Scale:
    name: str
    items: tuple[int, ...]  # positions in the questionnaire, from 0
    bands: tuple[tuple[int, str], ...]  # (lowest score, label), ascending
    multiply: int = 1


@dataclass(frozen=True)
class Instrument:
    name: str
    about: str
    question: str
    items: tuple[str, ...]
    options: tuple[tuple[int, str], ...]  # ascending
    scales: tuple[Scale, ...]
    source: str


_OFTEN = ((0, "Not at all"), (1, "Several days"), (2, "More than half the days"), (3, "Nearly every day"))


def _all(n: int) -> tuple[int, ...]:
    return tuple(range(n))


INSTRUMENTS: dict[str, Instrument] = {
    "PHQ9": Instrument(
        "PHQ-9", "Low mood, 9 questions", "Over the last 2 weeks, how often have you been bothered by any of the following problems?",
        ("Little interest or pleasure in doing things", "Feeling down, depressed, or hopeless", "Trouble falling or staying asleep, or sleeping too much",
         "Feeling tired or having little energy", "Poor appetite or overeating",
         "Feeling bad about yourself, or that you are a failure or have let yourself or your family down",
         "Trouble concentrating on things, such as reading the newspaper or watching television",
         "Moving or speaking so slowly that other people could have noticed? Or the opposite, being so fidgety or restless that you have been moving "
         "around a lot more than usual", "Thoughts that you would be better off dead or of hurting yourself in some way"),
        _OFTEN, (Scale("Total", _all(9), ((0, "minimal"), (5, "mild"), (10, "moderate"), (15, "moderately severe"), (20, "severe"))),),
        "Spitzer, Williams, Kroenke and colleagues. Free to use."),
    "GAD7": Instrument(
        "GAD-7", "Worry and anxiety, 7 questions", "Over the last 2 weeks, how often have you been bothered by the following problems?",
        ("Feeling nervous, anxious or on edge", "Not being able to stop or control worrying", "Worrying too much about different things", "Trouble relaxing",
         "Being so restless that it is hard to sit still", "Becoming easily annoyed or irritable", "Feeling afraid as if something awful might happen"),
        _OFTEN, (Scale("Total", _all(7), ((0, "minimal"), (5, "mild"), (10, "moderate"), (15, "severe"))),),
        "Spitzer, Williams, Kroenke and colleagues. Free to use."),
    "DASS21": Instrument(
        "DASS-21", "Mood, anxiety and stress, 21 questions",
        "Please read each statement and choose how much it applied to you over the past week. There are no right or wrong answers.",
        ("I found it hard to wind down", "I was aware of dryness of my mouth", "I couldn't seem to experience any positive feeling at all",
         "I experienced breathing difficulty (e.g. excessively rapid breathing, breathlessness in the absence of physical exertion)",
         "I found it difficult to work up the initiative to do things", "I tended to over-react to situations", "I experienced trembling (e.g. in the hands)",
         "I felt that I was using a lot of nervous energy", "I was worried about situations in which I might panic and make a fool of myself",
         "I felt that I had nothing to look forward to", "I found myself getting agitated", "I found it difficult to relax",
         "I felt down-hearted and blue", "I was intolerant of anything that kept me from getting on with what I was doing", "I felt I was close to panic",
         "I was unable to become enthusiastic about anything", "I felt I wasn't worth much as a person", "I felt that I was rather touchy",
         "I was aware of the action of my heart in the absence of physical exertion (e.g. sense of heart rate increase, heart missing a beat)",
         "I felt scared without any good reason", "I felt that life was meaningless"),
        ((0, "Did not apply to me at all"), (1, "Applied to me to some degree, or some of the time"),
         (2, "Applied to me to a considerable degree, or a good part of time"), (3, "Applied to me very much, or most of the time")),
        (Scale("Depression", (2, 4, 9, 12, 15, 16, 20), ((0, "normal"), (10, "mild"), (14, "moderate"), (21, "severe"), (28, "extremely severe")), 2),
         Scale("Anxiety", (1, 3, 6, 8, 14, 18, 19), ((0, "normal"), (8, "mild"), (10, "moderate"), (15, "severe"), (20, "extremely severe")), 2),
         Scale("Stress", (0, 5, 7, 10, 11, 13, 17), ((0, "normal"), (15, "mild"), (19, "moderate"), (26, "severe"), (34, "extremely severe")), 2)),
        "Lovibond & Lovibond (1995). Public domain."),
    "K10": Instrument(
        "K10", "General distress, 10 questions", "During the last 30 days, about how often did you feel…",
        ("tired out for no good reason?", "nervous?", "so nervous that nothing could calm you down?", "hopeless?", "restless or fidgety?",
         "so restless you could not sit still?", "depressed?", "that everything was an effort?", "so sad that nothing could cheer you up?", "worthless?"),
        ((1, "None of the time"), (2, "A little of the time"), (3, "Some of the time"), (4, "Most of the time"), (5, "All of the time")),
        (Scale("Total", _all(10), ((10, "low"), (16, "moderate"), (22, "high"), (30, "very high"))),), "Kessler et al. (2002). Free to use."),
    "PCL5": Instrument(
        "PCL-5", "After a very stressful experience, 20 questions",
        "Below is a list of problems that people sometimes have in response to a very stressful experience. Keeping your worst event in mind, choose how much you "
        "have been bothered by each problem in the past month.",
        ("Repeated, disturbing, and unwanted memories of the stressful experience?", "Repeated, disturbing dreams of the stressful experience?",
         "Suddenly feeling or acting as if the stressful experience were actually happening again (as if you were actually back there reliving it)?",
         "Feeling very upset when something reminded you of the stressful experience?",
         "Having strong physical reactions when something reminded you of the stressful experience (for example, heart pounding, trouble breathing, sweating)?",
         "Avoiding memories, thoughts, or feelings related to the stressful experience?",
         "Avoiding external reminders of the stressful experience (for example, people, places, conversations, activities, objects, or situations)?",
         "Trouble remembering important parts of the stressful experience?",
         "Having strong negative beliefs about yourself, other people, or the world (for example, having thoughts such as: I am bad, there is something seriously "
         "wrong with me, no one can be trusted, the world is completely dangerous)?",
         "Blaming yourself or someone else for the stressful experience or what happened after it?",
         "Having strong negative feelings such as fear, horror, anger, guilt, or shame?", "Loss of interest in activities that you used to enjoy?",
         "Feeling distant or cut off from other people?",
         "Trouble experiencing positive feelings (for example, being unable to feel happiness or have loving feelings for people close to you)?",
         "Irritable behavior, angry outbursts, or acting aggressively?", "Taking too many risks or doing things that could cause you harm?",
         "Being \"superalert\" or watchful or on guard?", "Feeling jumpy or easily startled?", "Having difficulty concentrating?",
         "Trouble falling or staying asleep?"),
        ((0, "Not at all"), (1, "A little bit"), (2, "Moderately"), (3, "Quite a bit"), (4, "Extremely")),
        (Scale("Total", _all(20), ((0, "below the usual follow-up range"), (31, "in the range where a fuller assessment is suggested"))),),
        "Weathers et al. (2013), US National Center for PTSD. Public domain."),
}


@dataclass(frozen=True)
class Wording:
    name: str
    about: str
    question: str
    items: tuple[str, ...]
    options: tuple[str, ...]  # same order as the instrument's
    source: str


# Published Hindi forms, copied exactly (spelling included): "PHQ9_Hindi for India" and "GAD7_Hindi for India" from phqscreeners.com.
# DASS-21, K10 and PCL-5 stay in English until their published Hindi forms have been checked in the same way.
HINDI: dict[str, Wording] = {
    "PHQ9": Wording(
        "PHQ-9", "मन का हाल, 9 सवाल", "पिछले 2 सप्ताहों में, आप इन समस्याओं में से किसी से भी कितनी बार परेशान रहे/रही हैं?",
        ("कुछ करने में बहुत कम दिलचस्पी या मज़ा आना", "उदास, अवसादग्रस्त या निराश महसूस करना", "नींद आने या सोये रहने में परेशानी, या फिर बहुत अधिक सोना",
         "थकान महसूस करना या बहुत कम ऊर्जा होना", "भूख कम लगना या ज़्यादा खाना",
         "अपने बारे में बुरा महसूस करना - या ऐसा महसूस करना कि आप नाकाम इंसान हैं और आपने खुद को और अपने परिवार को नीचा दिखाया है",
         "अखबार पढ़ने या टेलीविज़न देखने जैसी चीज़ों पर ध्यान देने में परेशानी",
         "इतना धीमे चलना-फिरना या बोलना कि लोगों का ध्यान जाये? या इसका उल्टा - इतना अस्थिर या बेचैन होना कि आप सामान्य से काफ़ी ज़्यादा हिलते-डुलते और चलते-फिरते रहे हैं",
         "ऐसे विचार कि आप मर जाते तो अच्छा होता या किसी ढंग से ख़ुद को नुक्सान पहुंचाना"),
        ("बिल्कुल नहीं", "कई दिन", "आधे से अधिक दिन", "लगभग हर दिन"), "Spitzer, Williams, Kroenke and colleagues. Hindi for India, free to use."),
    "GAD7": Wording(
        "GAD-7", "चिंता और घबराहट, 7 सवाल", "पिछले 2 सप्ताहों के दौरान, आप निम्नलिखित समस्याओं से कितनी बार परेशान हुए?",
        ("बेचैनी, चिंता या तनाव महसूस करना", "चिंता रोकने या नियंत्रित कर सकने में असफल रहना", "विभिन्न चीज़ों के लिए बहुत ज्यादा चिंता करना", "आराम करने मे परेशानी",
         "इतनी ज्यादा बेचैनी, कि स्थिर बैठना मुश्किल हो जाता है", "आसानी से चिढ़ना या खिजना", "डर महसूस होना कि शायद कुछ बहुत बुरा हो सकता है"),
        ("बिल्कुल नहीं", "कई दिनों तक", "आधे से ज्यादा दिनों तक", "लगभग रोज़ाना"), "Spitzer, Williams, Kroenke and colleagues. Hindi for India, free to use."),
}


def wording(kind: str, language: str | None) -> tuple[Wording, str]:
    """The questionnaire in the person's language where a published translation exists, else in English."""
    if language == "hi" and kind in HINDI:
        return HINDI[kind], "hi"
    i = INSTRUMENTS[kind]
    return Wording(i.name, i.about, i.question, i.items, tuple(label for _, label in i.options), i.source), "en"


def scale_results(kind: str, answers: list[int]) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for scale in INSTRUMENTS[kind].scales:
        score = sum(answers[i] for i in scale.items) * scale.multiply
        band = next(label for low, label in reversed(scale.bands) if score >= low)
        top = INSTRUMENTS[kind].options[-1][0] * len(scale.items) * scale.multiply
        out.append({"name": scale.name, "score": score, "max": top, "band": band})
    return out
