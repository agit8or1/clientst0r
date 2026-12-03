"""Damage diagrams (roadmap 49.30): every view renders with its click areas,
side views share one scale, and left/right are placed where a person looking
at that view would see them (front view mirrored, rear and top not)."""
from __future__ import annotations

import re

from django.template.loader import render_to_string
from django.test import SimpleTestCase

VIEWS = ('', '_passenger', '_front', '_rear', '_top')
KINDS = ('van', 'pickup')


def _render(kind, view):
    return render_to_string(f'vehicles/{kind}_diagram{view}.html', {})


def _areas(html):
    return set(re.findall(r'data-area="([^"]+)"', html))


def _pos(html, area):
    """Top-left of a rect click area, or the first point of a path."""
    tag = re.search(r'<[^>]*data-area="%s"[^>]*>' % re.escape(area), html).group(0)
    x = re.search(r'\bx="([\d.]+)"', tag)
    y = re.search(r'\by="([\d.]+)"', tag)
    if x and y:
        return float(x.group(1)), float(y.group(1))
    m = re.search(r'\bd="M\s*([\d.]+)[ ,]([\d.]+)', tag)
    return float(m.group(1)), float(m.group(2))


class DamageDiagramTests(SimpleTestCase):
    def test_every_view_renders_with_click_areas(self):
        for kind in KINDS:
            for view in VIEWS:
                with self.subTest(kind=kind, view=view):
                    html = _render(kind, view)
                    self.assertEqual(html.count('<svg'), 1)
                    self.assertGreaterEqual(len(_areas(html)), 10)

    def test_side_views_share_one_scale(self):
        for kind in KINDS:
            boxes = {re.search(r'viewBox="([^"]+)"', _render(kind, v)).group(1) for v in ('', '_passenger')}
            self.assertEqual(len(boxes), 1, kind)
            ends = {re.search(r'viewBox="([^"]+)"', _render(kind, v)).group(1) for v in ('_front', '_rear')}
            self.assertEqual(len(ends), 1, kind)

    def test_front_view_is_mirrored(self):
        # Facing the vehicle, its driver (left) side is on the viewer's right.
        for kind in KINDS:
            html = _render(kind, '_front')
            self.assertGreater(_pos(html, 'Driver Side Mirror')[0], _pos(html, 'Passenger Side Mirror')[0], kind)
            self.assertGreater(_pos(html, 'Front Left Wheel')[0], _pos(html, 'Front Right Wheel')[0], kind)

    def test_rear_view_is_not_mirrored(self):
        for kind in KINDS:
            html = _render(kind, '_rear')
            left = [a for a in _areas(html) if a.endswith('(L)')]
            self.assertTrue(left, kind)
            for a in left:
                self.assertLess(_pos(html, a)[0], _pos(html, a.replace('(L)', '(R)'))[0], (kind, a))

    def test_top_view_driver_side_below_with_nose_left(self):
        for kind in KINDS:
            html = _render(kind, '_top')
            self.assertGreater(_pos(html, 'Driver Side Mirror')[1], _pos(html, 'Passenger Side Mirror')[1], kind)
            self.assertGreater(_pos(html, 'Front Left Wheel')[1], _pos(html, 'Front Right Wheel')[1], kind)
