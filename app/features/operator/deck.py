"""카드 키와 정렬 순서는 고정하고 편집 가능한 이름은 최초 등록에만 사용한다."""

MAJOR = (
    ("바보", "THE FOOL"), ("마법사", "THE MAGICIAN"), ("여사제", "THE HIGH PRIESTESS"),
    ("여황제", "THE EMPRESS"), ("황제", "THE EMPEROR"), ("교황", "THE HIEROPHANT"),
    ("연인", "THE LOVERS"), ("전차", "THE CHARIOT"), ("힘", "STRENGTH"),
    ("은둔자", "THE HERMIT"), ("운명의 수레바퀴", "WHEEL OF FORTUNE"), ("정의", "JUSTICE"),
    ("매달린 사람", "THE HANGED MAN"), ("죽음", "DEATH"), ("절제", "TEMPERANCE"),
    ("악마", "THE DEVIL"), ("탑", "THE TOWER"), ("별", "THE STAR"),
    ("달", "THE MOON"), ("태양", "THE SUN"), ("심판", "JUDGEMENT"), ("세계", "THE WORLD"),
)
SUITS = {"wands": "완드", "cups": "컵", "swords": "소드", "pentacles": "펜타클"}
RANKS = (
    ("에이스", "ACE"), ("2", "TWO"), ("3", "THREE"), ("4", "FOUR"), ("5", "FIVE"),
    ("6", "SIX"), ("7", "SEVEN"), ("8", "EIGHT"), ("9", "NINE"), ("10", "TEN"),
    ("페이지", "PAGE"), ("나이트", "KNIGHT"), ("퀸", "QUEEN"), ("킹", "KING"),
)
DECK = {f"major-{index:02}": pair for index, pair in enumerate(MAJOR)}
for suit, name in SUITS.items():
    for index, (rank, english) in enumerate(RANKS, 1):
        DECK[f"{suit}-{index:02}"] = (f"{name} {rank}", f"{english} OF {suit.upper()}")

# 공통 뒷면도 같은 저장·교체 절차를 사용하되 추첨 대상에서는 제외한다.
ASSETS = {**DECK, "back": ("공통 뒷면", "CARD BACK")}
