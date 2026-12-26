/** Whether something like a question was asked before, going by its words. It may be wrong, so the page only says
 *  that it may be so, and stays out of the way. */

const COMMON = new Set(("a an and are as at be been best better between but by can could cause causes did do does effect effects evidence "
  + "for from good has have how if in into is it its less make mean more most much new no not of on or our really should so some than "
  + "that the their them there they this to use used using vs was we were what when where whether which who why will with without work "
  + "works worth would you your").split(" "));
const LONG = 6; // letters. More of a word are not looked at, so that "heating" and "heat pumps" still meet at "heatin" and "heat"
const RARE = 2; // questions that a long word may be in to tell what a question is about

const terms = (text) => [...new Set((text.toLowerCase().match(/[\p{L}\p{N}]{2,}/gu) ?? []).filter((word) => !COMMON.has(word))
  .map((word) => word.slice(0, LONG)))];

/** The finished run that a question comes closest to, or nothing. Words that hardly any other question has say more
 *  than others. Without one of those, two thirds of the words have to be there. */
export function similar(question, runs) {
  const wanted = terms(question);
  if (!wanted.length) return null;
  const asked = runs.map((run) => ({ run, words: new Set(terms(run.question)) }));
  const rare = new Set(wanted.filter((word) => word.length === LONG && asked.filter(({ words }) => words.has(word)).length <= RARE));
  const [best] = asked.filter(({ run }) => run.status === "done").map(({ run, words }) => {
    const shared = wanted.filter((word) => words.has(word)), telling = shared.filter((word) => rare.has(word)).length;
    const enough = shared.length >= wanted.length * (telling ? 1 / 2 : 2 / 3) && shared.length + telling >= 2;
    return { run, points: enough ? shared.length + telling : 0 };
  }).filter(({ points }) => points).sort((a, b) => b.points - a.points || Date.parse(b.run.created) - Date.parse(a.run.created));
  return best?.run ?? null;
}
