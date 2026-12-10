from __future__ import annotations

from dataopt.engine_sdk import (
    IMAGE_PLACEHOLDER,
    image_links,
    replace_image_links,
    rewrite_image_links,
)


def test_image_links_finds_markdown_and_html_links_in_order() -> None:
    markdown = (
        "![a](images/one.png)\n"
        '<table><tr><td><img src="images/two.jpg" alt=""></td></tr></table>\n'
        '![b](<./images/three (x).png> "title")\n'
        "[not an image](images/four.png)\n"
        "![c](images/f%C3%BCnf.png)\n"
    )
    assert image_links(markdown) == [
        "images/one.png",
        "images/two.jpg",
        "images/three (x).png",
        "images/fünf.png",
    ]


def test_rewrite_changes_only_the_destination() -> None:
    markdown = '![alt *x*](a.png "t") and <img src="b.png" width="3">  ![](c.png)'
    rewritten = rewrite_image_links(
        markdown, lambda dest: None if dest == "c.png" else "out/" + dest
    )
    assert rewritten == '![alt *x*](out/a.png "t") and <img src="out/b.png" width="3">  ![](c.png)'


def test_replace_with_placeholder_keeps_other_links() -> None:
    markdown = "Text\n\n![](a.png)\n\n![](keep.png)\n"
    assert replace_image_links(markdown, ["a.png"], IMAGE_PLACEHOLDER) == (
        f"Text\n\n{IMAGE_PLACEHOLDER}\n\n![](keep.png)\n"
    )


def test_replace_with_nothing_leaves_no_extra_blank_lines() -> None:
    markdown = "![](a.png)\n\nIntro\n\n![](a.png)\n\nFigure 1: caption\n\nInline ![](a.png) text\n"
    assert replace_image_links(markdown, ["a.png"], "") == (
        "Intro\n\nFigure 1: caption\n\nInline  text\n"
    )


def test_replace_without_matches_returns_the_text_unchanged() -> None:
    markdown = "![](other.png)\n"
    assert replace_image_links(markdown, ["a.png"], "") is markdown
