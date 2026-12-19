from sandbox_app.shipping import label_count


def test_label_count_adds_three() -> None:
    assert label_count(1) == 4
