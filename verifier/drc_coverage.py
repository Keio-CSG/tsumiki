"""Conservative SKY130 checks for independently reproduced Magic coverage gaps.

The original public deck and Phase-0 extension are unmodified. These rules
are independently checked against the saved KLayout counterexamples.
"""
import hashlib,os
from pathlib import Path
import klayout.db as k
from verifier.drc_addendum import check as phase0_check
VERSION='sky130.drc_coverage.3.draft'
def check(path):
    base=phase0_check(path);ly=k.Layout();ly.read(str(path));tops=ly.top_cells()
    if len(tops)!=1:raise ValueError('Expected one GDS top')
    def region(layer):return k.Region(tops[0].begin_shapes_rec(ly.layer(layer,44))).merged()
    via2=region(69);via3=region(70)-region(89)
    spacing=via2.space_check(round(.2/ly.dbu),False,k.Region.Euclidian)
    long_edges=[edge for poly in via3.each() for edge in poly.each_edge() if edge.length()>(.2/ly.dbu)+1]
    # Check the full rectangular cut extent too: two overlapping cuts merge
    # into one oversized polygon and must not evade a spacing-only check.
    via2_long=[edge for poly in via2.each() for edge in poly.each_edge() if edge.length()>(.2/ly.dbu)+1]
    rules=base['rules']|{'via2.2':spacing.size(),'via3.1_b':len(long_edges),
        'via2.1a':sum(poly.area()!=poly.bbox().area() for poly in via2.each()),
        'via2.1a_a':via2.width_check(round(.2/ly.dbu),False,k.Region.Euclidian).size(),
        'via2.1a_b':len(via2_long),'via3.1':sum(poly.area()!=poly.bbox().area() for poly in via3.each()),
        'via3.1_a':via3.width_check(round(.2/ly.dbu),False,k.Region.Euclidian).size(),
        'via3.2':via3.space_check(round(.2/ly.dbu),False,k.Region.Euclidian).size()}
    locations=[{'rule':'via2.2','shape':pair.to_s()} for pair in list(spacing.each())[:20]]
    locations += [{'rule':'via3.1_b','shape':edge.to_s()} for edge in long_edges[:20]]
    details=[]
    def located(rule,objects):
        for obj in list(objects)[:20]:
            b=obj.bbox();details.append({'rule':rule,'bbox_um':[v*ly.dbu for v in [b.left,b.bottom,b.right,b.top]],'shape_dbu':obj.to_s()})
    located('via2.2',spacing.each());located('via2.1a_b',via2_long);located('via3.1_b',long_edges)
    located('via3.2',via3.space_check(round(.2/ly.dbu),False,k.Region.Euclidian).each())
    located('via2.1a_a',via2.width_check(round(.2/ly.dbu),False,k.Region.Euclidian).each())
    located('via3.1_a',via3.width_check(round(.2/ly.dbu),False,k.Region.Euclidian).each())
    for layer,rule,operation,distance in [(79,'urpm.1a','width_check',1.27),(89,'capm.2a','space_check',.84)]:
        mask=k.Region(tops[0].begin_shapes_rec(ly.layer(layer,20 if layer==79 else 44))).merged()
        located(rule,getattr(mask,operation)(round(distance/ly.dbu),False,k.Region.Euclidian).each())
    return base|{'version':VERSION,'rules':rules,'pass':not any(rules.values()),'locations_dbu':locations,'locations':details,
                 'source_rule_definitions':{'via2.2':'public KLayout deck via2.space(0.2,euclidian)','via3.1_b':'public KLayout deck via3 edge max .2um+1dbu; cap identifier excluded from cut interpretation'},
                 'reference_KLayout_deck_sha256':(lambda _p: hashlib.sha256(_p.read_bytes()).hexdigest() if _p and _p.is_file() else None)(__import__('verifier.pdk_config', fromlist=['get_pdk_config']).get_pdk_config().klayout_drc)}
