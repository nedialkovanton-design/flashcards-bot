import re
import fitz  # PyMuPDF

PDF_FILE = "tests.pdf"

def extract_clean_lines(pdf_path: str) -> list[str]:
    doc = fitz.open(pdf_path)
    lines = []
    for page in doc:
        # Извлекаем текст блоками в естественном порядке чтения
        blocks = page.get_text("blocks")
        blocks.sort(key=lambda b: (round(b[1], 1), round(b[0], 1)))
        for b in blocks:
            text = b[4].strip()
            if not text:
                continue
            for line in text.splitlines():
                l = line.strip()
                if l:
                    lines.append(l)
    return lines

def parse_lines(lines: list[str]) -> list[str]:
    quizzes = []
    i = 0
    n = len(lines)

    while i < n:
        # Ищем маркер начала блока вариантов: "Вопрос XОтвет" или "Question XAnswer"
        if re.match(r"^(?:Вопрос|Question)\s*\d+\s*(?:Ответ|Answer)$", lines[i], re.IGNORECASE):
            # 1. Собираем текст вопроса из строк ПЕРЕД маркером (до предыдущего правильного ответа или разделителя)
            q_parts = []
            j = i - 1
            while j >= 0:
                prev = lines[j]
                if any(k in prev for k in [
                    "Правильный ответ", "Правильные ответы",
                    "The correct answer", "The correct answers",
                    "Отзыв", "Feedback", "----", "GIFT:"
                ]):
                    break
                # Пропускаем служебные строки
                if not prev.startswith("::") and "АКУШЕРСТВО И ГИНЕКОЛОГИЯ" not in prev:
                    q_parts.insert(0, prev)
                j -= 1

            # Склеиваем вопрос и убираем дублирование из-за GIFT-пометок
            question = " ".join(q_parts).strip()
            if "преобразованная в формат GIFT:" in question:
                question = question.split("преобразованная в формат GIFT:")[-1].strip()

            # 2. Собираем варианты ответов ПОСЛЕ маркера до слова "Отзыв" или "Feedback"
            i += 1
            raw_opts = []
            while i < n and not re.match(r"^(?:Отзыв|Feedback)$", lines[i], re.IGNORECASE):
                raw_opts.append(lines[i])
                i += 1

            # Склеиваем разорванные переносами варианты ответов
            options = []
            for opt_line in raw_opts:
                if options and (
                    opt_line[0].islower()
                    or opt_line.startswith(("/", "(", "и ", "в ", "на ", "с ", "к ", "по ", "от ", "при ", "или "))
                ):
                    options[-1] += " " + opt_line
                else:
                    options.append(opt_line)

            # 3. Читаем правильный ответ после "Отзыв" / "Feedback"
            i += 1  # пропускаем само слово Отзыв/Feedback
            ans_lines = []
            while i < n:
                curr = lines[i]
                # Останавливаемся, когда начинается следующий вопрос или следующий маркер
                if re.match(r"^(?:Вопрос|Question)\s*\d+\s*(?:Ответ|Answer)$", curr, re.IGNORECASE):
                    break
                ans_lines.append(curr)
                # Если набрали строку с ответом и следующая строка уже похожа на новый вопрос (заканчивается на ? или :)
                if len(ans_lines) >= 2 and (curr.endswith("?") or curr.endswith(":") or curr.endswith("}")):
                    # Убираем эту последнюю строку из ответа — она относится к следующему вопросу
                    ans_lines.pop()
                    break
                i += 1

            ans_block = " ".join(ans_lines).strip()
            ans_match = re.search(
                r"(?:Правильные? ответы?|The correct answers? (?:is|are))[:\s]+(.+)",
                ans_block,
                flags=re.IGNORECASE
            )

            if question and len(options) >= 2 and ans_match:
                correct_raw = ans_match.group(1).strip().rstrip(".").strip("'")
                # Для коротких ответов (например "1", "5", "Да", "True") проверяем точное совпадение,
                # для длинных — вхождение в строку правильных ответов
                formatted_opts = []
                matched = 0
                for opt in options:
                    opt_clean = opt.strip().rstrip(".")
                    if len(opt_clean) <= 5:
                        is_corr = opt_clean.lower() in [x.strip().lower() for x in correct_raw.split(",")]
                    else:
                        is_corr = (opt_clean.lower() in correct_raw.lower()) or (correct_raw.lower() in opt_clean.lower())

                    if is_corr:
                        formatted_opts.append(f"*{opt}")
                        matched += 1
                    else:
                        formatted_opts.append(opt)

                if matched >= 1:
                    quizzes.append(f"{question}\n" + "\n".join(formatted_opts))
            continue
        i += 1

    return quizzes

def main():
    all_lines = extract_clean_lines(PDF_FILE)

    # Находим индекс разделителя "АКУШЕРСТВО И ГИНЕКОЛОГИЯ"
    split_idx = next((idx for idx, l in enumerate(all_lines) if "АКУШЕРСТВО И ГИНЕКОЛОГИЯ" in l), None)

    if split_idx is not None:
        general_lines = all_lines[:split_idx]
        obgyn_lines = all_lines[split_idx + 1:]
    else:
        general_lines = all_lines
        obgyn_lines = []

    general_quizzes = parse_lines(general_lines)
    obgyn_quizzes = parse_lines(obgyn_lines)

    with open("general_tests.txt", "w", encoding="utf-8") as f:
        f.write("\n---\n".join(general_quizzes))

    with open("obgyn_tests.txt", "w", encoding="utf-8") as f:
        f.write("\n---\n".join(obgyn_quizzes))

    print("Готово! Результат конвертации:")
    print(f"• general_tests.txt: {len(general_quizzes)} вопросов")
    print(f"• obgyn_tests.txt: {len(obgyn_quizzes)} вопросов")

if __name__ == "__main__":
    main()
