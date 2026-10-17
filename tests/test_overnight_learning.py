from echo_core import overnight_learning as overnight


def test_format_log_block_keeps_full_content():
    text = "дерево " * 10
    assert overnight._format_log_block(text) == text                       # обычный ответ пишется целиком
    assert overnight._format_log_block(text, max_chars=20) == text[:20] + "..."   # огромный — с обрезкой
