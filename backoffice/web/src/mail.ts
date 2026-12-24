// The first draft of an e-mail to an account, from why it needs a look. It only
// opens in the owner's mail program: nothing is sent from here. Pure.

import type { User } from "./api.ts";
import type { Reason } from "./users.ts";

type Lang = "es" | "en";

const SPANISH = new Set(
  "ES AD MX AR CO CL PE UY EC VE BO PY CR PA DO GT HN SV NI".split(" "),
);

/** The language they chose; else the one of the country, when it is known. */
export const mailLanguage = (u: User): Lang =>
  u.language
    ? /^(es|ca|gl|eu)/.test(u.language)
      ? "es"
      : "en"
    : !u.country || SPANISH.has(u.country)
      ? "es"
      : "en";

const BODY: Record<Lang, Record<Reason["id"] | "none", string>> = {
  es: {
    importError:
      "He visto que tu último archivo no se importó bien y quiero arreglarlo. ¿De qué bróker es? Si me respondes con lo que esperabas ver, lo reviso yo mismo.",
    noImport:
      "Gracias por darte de alta. He visto que aún no tienes tu cartera dentro. ¿Te frenó algo? Si no tienes el extracto a mano, puedes escribir tus posiciones, y si me dices tu bróker te cuento de dónde se saca.",
    faults:
      "He visto que la app te ha dado fallos en los últimos días. Lo siento. ¿Recuerdas qué estabas haciendo? Me ayudaría a arreglarlo.",
    fading:
      "Usabas MyBrainStock a menudo y hace unos días que no entras. ¿Echaste algo en falta o hubo algo que no te convenció?",
    downvote:
      "Vi que una respuesta del asistente no te sirvió. ¿Qué esperabas que te dijera? Lo uso para mejorarlo.",
    none: "¿Qué tal te va con MyBrainStock? ¿Hay algo que eches en falta?",
  },
  en: {
    importError:
      "I saw that your last file did not import properly and I would like to fix it. Which broker is it from? If you tell me what you expected to see, I will look into it myself.",
    noImport:
      "Thanks for signing up. I saw that your portfolio is not in yet. Did anything get in the way? If you do not have the statement at hand you can type your positions, and if you tell me your broker I will explain where to find it.",
    faults:
      "I saw that the app failed for you in the last few days. Sorry about that. Do you remember what you were doing? It would help me fix it.",
    fading:
      "You used MyBrainStock often and have not been back for some days. Was something missing, or was there anything you did not like?",
    downvote:
      "I saw that one of the assistant's answers was no use to you. What did you expect it to say? I use this to improve it.",
    none: "How are you getting on with MyBrainStock? Is anything missing?",
  },
};

/** What broke on our side is asked about before what they have not done. */
function topic(why: Reason[]): Reason["id"] | "none" {
  const ours = why.find((r) => r.id === "importError" || r.id === "faults");
  return (ours ?? why[0])?.id ?? "none";
}

/** A mailto: link with the draft; "" for an account with no address. */
export function mailto(u: User, why: Reason[]): string {
  if (!u.email.includes("@")) return "";
  const lang = mailLanguage(u);
  const first = u.name.trim().split(/\s+/)[0];
  const hello = `${lang === "es" ? "Hola" : "Hi"}${first ? ` ${first}` : ""},`;
  const me =
    lang === "es" ? "Soy Ignasi, de MyBrainStock." : "I am Ignasi, from MyBrainStock.";
  const bye = lang === "es" ? "Un saludo,\nIgnasi" : "Best,\nIgnasi";
  const subject =
    lang === "es" ? "Tu cuenta de MyBrainStock" : "Your MyBrainStock account";
  const body = `${hello}\n\n${me} ${BODY[lang][topic(why)]}\n\n${bye}\n`;
  return `mailto:${encodeURIComponent(u.email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body.replaceAll("\n", "\r\n"))}`;
}
