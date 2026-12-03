"""M7 P2: 「AX又はAYのC」の修飾語反復は並列が明示されているため警告しない"""
from meisai_checker.patent.ambiguity import _check_or_no


def test_repeated_modifier_not_flagged():
    assert _check_or_no(1, '散布時の風速又は散布時の風向に応じて') == []
    assert _check_or_no(1, '上面の幅又は上面の高さに応じて') == []


def test_genuine_ambiguity_still_flagged():
    assert _check_or_no(1, '温度又は湿度の変化に応じて')
    assert _check_or_no(1, '第１の温度又は第２の温度の差')


def test_repeated_head_with_other_particles_not_flagged():
    assert _check_or_no(1, '散布時の風速又は散布時における風向の変化') == []
    assert _check_or_no(1, '散布時における風速又は散布時の風向に応じて') == []
    assert _check_or_no(1, '温度又は温度の変化に応じて') == []


def test_node_particle_not_flagged():
    # 「ので」の準体助詞「の」を連体の「の」と取り違えない
    assert _check_or_no(1, '直接あるいは近傍で常に観測確認できるので') == []


def test_remaining_is_info():
    assert all(i['level'] == 'info' for i in _check_or_no(1, '温度又は湿度の変化に応じて'))
