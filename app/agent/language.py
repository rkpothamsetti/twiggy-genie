"""Which language to answer in. Small models get this wrong, and code does not."""

import re

# Everyday words that show English letters are being used for Hindi. None is also an English word.
HINGLISH = set(
    "hai hain ho mujhe mujhko mera meri mere aap aapka aapke aapki kya kyu kyun kaise kuch kuchh "
    "chahiye chahie nahi nahin aur ke ka ki ko se mein wala wali khana khaana khane kha karo kar "
    "kardo karna karein dena dedo andar kam haan theek thik accha acha bhai yaar bhej mangwa "
    "mangao abhi aaj meetha teekha thoda zyada sasta jaldi".split()
)


def language_of(message: str) -> str | None:
    """None when the message is too short to tell, such as "ok" or "yes"."""
    if re.search(r"[\u0900-\u097f]", message):
        return "Hindi, in Devanagari letters"
    words = re.findall(r"[a-z]+", message.lower())
    if HINGLISH & set(words):
        return "Hinglish, in English letters"
    return "English" if len(words) >= 3 else None
