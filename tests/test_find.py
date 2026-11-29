from abridgeit.gui.find_bar import fold, places


def test_folding_keeps_positions():
    text = "Café “Señor” O’Neil ﬁn 𝒳 ½ end"
    assert len(fold(text)) == len(text.encode("utf-16-le")) // 2
    assert places(fold(text), "cafe") == [0] and places(fold(text), "o'neil") == [13]
    assert places(fold("a b a"), " ") == [] and places(fold("one\ntwo"), "one two") == [0]
