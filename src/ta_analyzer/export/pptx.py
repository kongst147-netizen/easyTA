# -*- coding: utf-8 -*-
"""PPTX 导出：手写 OOXML 打包（P3 从 v1 main.py 原样迁出）。

来源：v1 main.py:69-77（XML 命名空间常量与 ET 前缀注册）、80-303
（_ppt_q / _png_dimensions / _ppt_slide_xml / _ppt_slide_rels /
_ppt_new_package / _ppt_write_new / _ppt_append_slide）。
文档属性使用当前软件名称。其他生成内容由 tools/check_pptx_equivalence.py
与 v1 逐 ZIP 成员比对。
"""
import os
import re
import struct
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr
from datetime import datetime, timezone

from .. import APP_NAME

_P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PR_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_XML_NS = "http://www.w3.org/XML/1998/namespace"
for _prefix, _uri in (("p", _P_NS), ("a", _A_NS), ("r", _R_NS)):
    ET.register_namespace(_prefix, _uri)
ET.register_namespace("", _PR_NS)


def _ppt_q(ns, tag):
    return f"{{{ns}}}{tag}"


def _serialize_content_types(root):
    """Serialize [Content_Types].xml with the default OOXML content-types namespace."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<Types xmlns="{_CT_NS}">',
    ]
    for child in root:
        local = child.tag.split("}", 1)[-1]
        attrs = " ".join(f"{k}={quoteattr(str(v))}" for k, v in child.attrib.items())
        lines.append(f"  <{local} {attrs}/>" if attrs else f"  <{local}/>")
    lines.append("</Types>")
    return "\n".join(lines).encode("utf-8")


def _png_dimensions(image):
    """Read a PNG's intrinsic pixel dimensions without requiring Pillow."""
    if isinstance(image, (bytes, bytearray)) and image[:8] == b"\x89PNG\r\n\x1a\n" and len(image) >= 24:
        return struct.unpack(">II", image[16:24])
    return 1, 1


def _ppt_slide_xml(image_count, width, height, image_sizes=None):
    p = lambda tag: _ppt_q(_P_NS, tag)
    a = lambda tag: _ppt_q(_A_NS, tag)
    root = ET.Element(p("sld"), {"showMasterSp": "1", "showMasterPhAnim": "1"})
    c_sld = ET.SubElement(root, p("cSld"))
    tree = ET.SubElement(c_sld, p("spTree"))
    nv_grp = ET.SubElement(tree, p("nvGrpSpPr"))
    ET.SubElement(nv_grp, p("cNvPr"), {"id": "1", "name": ""})
    ET.SubElement(nv_grp, p("cNvGrpSpPr"))
    ET.SubElement(nv_grp, p("nvPr"))
    grp_sp_pr = ET.SubElement(tree, p("grpSpPr"))
    grp_xfrm = ET.SubElement(grp_sp_pr, a("xfrm"))
    ET.SubElement(grp_xfrm, a("off"), {"x": "0", "y": "0"})
    ET.SubElement(grp_xfrm, a("ext"), {"cx": "0", "cy": "0"})
    ET.SubElement(grp_xfrm, a("chOff"), {"x": "0", "y": "0"})
    ET.SubElement(grp_xfrm, a("chExt"), {"cx": "0", "cy": "0"})

    margin = 180000
    gap = 120000
    # Keep the application's three-quadrant arrangement: heatmap at upper
    # left, kinetics at upper right, and spectrum at lower left.  The fourth
    # quadrant is intentionally left empty (there is no control panel in PPT).
    left_w = int((width - 2 * margin - gap) * 0.56)
    right_w = width - 2 * margin - gap - left_w
    top_h = (height - 2 * margin - gap) // 2
    slots = [
        (margin, margin, left_w, top_h),
        (margin + left_w + gap, margin, right_w, top_h),
        (margin, margin + top_h + gap, left_w, top_h),
    ]
    sizes = image_sizes or [(1, 1)] * image_count

    for idx in range(min(image_count, len(slots))):
        slot_x, slot_y, slot_w, slot_h = slots[idx]
        src_w, src_h = sizes[idx] if idx < len(sizes) else (1, 1)
        src_ratio = max(float(src_w) / max(src_h, 1), 1e-9)
        slot_ratio = float(slot_w) / max(slot_h, 1)
        if src_ratio >= slot_ratio:
            pic_w = slot_w
            pic_h = max(1, int(pic_w / src_ratio))
        else:
            pic_h = slot_h
            pic_w = max(1, int(pic_h * src_ratio))
        x = slot_x + (slot_w - pic_w) // 2
        pic_y = slot_y + (slot_h - pic_h) // 2
        pic = ET.SubElement(tree, p("pic"))
        nv = ET.SubElement(pic, p("nvPicPr"))
        ET.SubElement(nv, p("cNvPr"), {"id": str(idx + 2),
                                        "name": f"TA plot {idx + 1}"})
        c_nv_pic_pr = ET.SubElement(nv, p("cNvPicPr"))
        ET.SubElement(c_nv_pic_pr, a("picLocks"), {"noChangeAspect": "1"})
        ET.SubElement(nv, p("nvPr"))
        fill = ET.SubElement(pic, p("blipFill"))
        ET.SubElement(fill, a("blip"),
                      {_ppt_q(_R_NS, "embed"): f"rId{idx + 2}"})
        stretch = ET.SubElement(fill, a("stretch"))
        ET.SubElement(stretch, a("fillRect"))
        sp = ET.SubElement(pic, p("spPr"))
        xfrm = ET.SubElement(sp, a("xfrm"))
        ET.SubElement(xfrm, a("off"), {"x": str(x), "y": str(pic_y)})
        ET.SubElement(xfrm, a("ext"), {"cx": str(pic_w), "cy": str(pic_h)})
        geom = ET.SubElement(sp, a("prstGeom"), {"prst": "rect"})
        ET.SubElement(geom, a("avLst"))
    clr = ET.SubElement(root, p("clrMapOvr"))
    ET.SubElement(clr, a("masterClrMapping"))
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _ppt_slide_rels(image_count):
    rel = ET.Element(_ppt_q(_PR_NS, "Relationships"))
    ET.SubElement(rel, _ppt_q(_PR_NS, "Relationship"), {
        "Id": "rId1",
        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout",
        "Target": "../slideLayouts/slideLayout1.xml",
    })
    for idx in range(image_count):
        ET.SubElement(rel, _ppt_q(_PR_NS, "Relationship"), {
            "Id": f"rId{idx + 2}",
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
            "Target": f"../media/image{idx + 1}.png",
        })
    return ET.tostring(rel, encoding="utf-8", xml_declaration=True)


def _ppt_new_package(images):
    width, height = 12192000, 6858000
    p = lambda tag: _ppt_q(_P_NS, tag)
    rel = lambda tag: _ppt_q(_PR_NS, tag)
    ct = lambda tag: _ppt_q(_CT_NS, tag)
    parts = {}

    parts["[Content_Types].xml"] = _serialize_content_types(ET.fromstring(f'''<Types xmlns="{_CT_NS}">
      <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
      <Default Extension="xml" ContentType="application/xml"/>
      <Default Extension="png" ContentType="image/png"/>
      <Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
      <Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>
      <Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>
      <Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>
      <Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
      <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
      <Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
    </Types>'''))
    parts["_rels/.rels"] = ET.tostring(ET.fromstring(f'''<Relationships xmlns="{_PR_NS}">
      <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
      <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
      <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
    </Relationships>'''), encoding="utf-8", xml_declaration=True)
    parts["ppt/presentation.xml"] = ET.tostring(ET.fromstring(f'''<p:presentation xmlns:p="{_P_NS}" xmlns:a="{_A_NS}" xmlns:r="{_R_NS}">
      <p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>
      <p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>
      <p:sldSz cx="{width}" cy="{height}"/><p:notesSz cx="6858000" cy="9144000"/>
      <p:defaultTextStyle/>
    </p:presentation>'''), encoding="utf-8", xml_declaration=True)
    parts["ppt/_rels/presentation.xml.rels"] = ET.tostring(ET.fromstring(f'''<Relationships xmlns="{_PR_NS}">
      <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>
      <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
    </Relationships>'''), encoding="utf-8", xml_declaration=True)
    parts["ppt/slides/slide1.xml"] = _ppt_slide_xml(
        len(images), width, height, [_png_dimensions(image) for image in images])
    parts["ppt/slides/_rels/slide1.xml.rels"] = _ppt_slide_rels(len(images))
    parts["ppt/slideLayouts/slideLayout1.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldLayout xmlns:a="{_A_NS}" xmlns:r="{_R_NS}" xmlns:p="{_P_NS}" type="blank" preserve="1"><p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'''.encode()
    parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="{_PR_NS}"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/></Relationships>'''.encode()
    parts["ppt/slideMasters/slideMaster1.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldMaster xmlns:a="{_A_NS}" xmlns:r="{_R_NS}" xmlns:p="{_P_NS}"><p:cSld name="Master"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>'''.encode()
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="{_PR_NS}"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/></Relationships>'''.encode()
    parts["ppt/theme/theme1.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="{_A_NS}" name="TA Analyzer"><a:themeElements><a:clrScheme name="Office"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1><a:dk2><a:srgbClr val="1F2937"/></a:dk2><a:lt2><a:srgbClr val="F8FAFC"/></a:lt2><a:accent1><a:srgbClr val="2563EB"/></a:accent1><a:accent2><a:srgbClr val="059669"/></a:accent2><a:accent3><a:srgbClr val="E11D48"/></a:accent3><a:accent4><a:srgbClr val="7C3AED"/></a:accent4><a:accent5><a:srgbClr val="D97706"/></a:accent5><a:accent6><a:srgbClr val="0891B2"/></a:accent6><a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink></a:clrScheme><a:fontScheme name="Office"><a:majorFont><a:latin typeface="Aptos Display"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="Aptos"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme><a:fmtScheme name="Office"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst><a:lnStyleLst><a:ln w="6350" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="12700" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="19050" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst><a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst><a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme></a:themeElements><a:objectDefaults/><a:extraClrSchemeLst/></a:theme>'''.encode()
    parts["docProps/core.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{APP_NAME} plots</dc:title><dc:creator>{APP_NAME}</dc:creator><dcterms:created xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="dcterms:W3CDTF">{datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}</dcterms:created></cp:coreProperties>'''.encode()
    parts["docProps/app.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>{APP_NAME}</Application><PresentationFormat>Widescreen</PresentationFormat><Slides>1</Slides></Properties>'''.encode()
    for idx, image in enumerate(images, 1):
        parts[f"ppt/media/image{idx}.png"] = image
    return parts


def _ppt_write_new(path, images):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in _ppt_new_package(images).items():
            archive.writestr(name, data)


def _ppt_append_slide(path, images):
    with zipfile.ZipFile(path, "r") as source:
        files = {info.filename: source.read(info.filename) for info in source.infolist()}
    pres_name = "ppt/presentation.xml"
    rel_name = "ppt/_rels/presentation.xml.rels"
    p = lambda tag: _ppt_q(_P_NS, tag)
    rel = lambda tag: _ppt_q(_PR_NS, tag)
    ct = lambda tag: _ppt_q(_CT_NS, tag)
    pres = ET.fromstring(files[pres_name])
    pres_rels = ET.fromstring(files[rel_name])
    slide_nums = [int(m.group(1)) for name in files
                  if (m := re.match(r"ppt/slides/slide(\d+)\.xml$", name))]
    slide_num = max(slide_nums or [0]) + 1
    existing_media = [int(m.group(1)) for name in files
                      if (m := re.match(r"ppt/media/image(\d+)\.png$", name))]
    media_start = max(existing_media or [0]) + 1
    rel_ids = [int(m.group(1)) for elem in pres_rels
               if (m := re.match(r"rId(\d+)", elem.get("Id", "")))]
    new_rel_id = f"rId{max(rel_ids or [0]) + 1}"
    slide_ids = [int(elem.get("id", "0")) for elem in pres.find("p:sldIdLst", {"p": _P_NS})]
    new_slide_id = max(slide_ids or [255]) + 1
    sz = pres.find("p:sldSz", {"p": _P_NS})
    width = int(sz.get("cx", 12192000)) if sz is not None else 12192000
    height = int(sz.get("cy", 6858000)) if sz is not None else 6858000

    files[f"ppt/slides/slide{slide_num}.xml"] = _ppt_slide_xml(
        len(images), width, height, [_png_dimensions(image) for image in images])
    slide_rel = _ppt_slide_rels(len(images))
    # Rewrite the generated targets for the existing deck.  Most decks have
    # slideLayout1, but reusing another available blank/layout part keeps the
    # append operation compatible with decks whose layouts start at a higher
    # index.
    slide_rel_root = ET.fromstring(slide_rel)
    layout_parts = sorted(name for name in files
                          if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", name))
    layout_target = "../slideLayouts/slideLayout1.xml"
    if "ppt/slideLayouts/slideLayout1.xml" not in files and layout_parts:
        layout_target = "../slideLayouts/" + os.path.basename(layout_parts[0])
    for idx, elem in enumerate(slide_rel_root.findall("rel:Relationship", {"rel": _PR_NS})):
        if idx == 0:
            elem.set("Target", layout_target)
        else:
            elem.set("Target", f"../media/image{media_start + idx - 1}.png")
    files[f"ppt/slides/_rels/slide{slide_num}.xml.rels"] = ET.tostring(
        slide_rel_root, encoding="utf-8", xml_declaration=True)
    for idx, image in enumerate(images):
        files[f"ppt/media/image{media_start + idx}.png"] = image

    ET.SubElement(pres.find("p:sldIdLst", {"p": _P_NS}), p("sldId"),
                  {"id": str(new_slide_id), _ppt_q(_R_NS, "id"): new_rel_id})
    ET.SubElement(pres_rels, rel("Relationship"), {
        "Id": new_rel_id,
        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide",
        "Target": f"slides/slide{slide_num}.xml",
    })
    files[pres_name] = ET.tostring(pres, encoding="utf-8", xml_declaration=True)
    files[rel_name] = ET.tostring(pres_rels, encoding="utf-8", xml_declaration=True)
    types = ET.fromstring(files["[Content_Types].xml"])
    ET.SubElement(types, ct("Override"), {
        "PartName": f"/ppt/slides/slide{slide_num}.xml",
        "ContentType": "application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
    })
    files["[Content_Types].xml"] = _serialize_content_types(types)
    fd, temp_path = tempfile.mkstemp(suffix=".pptx", dir=os.path.dirname(os.path.abspath(path)))
    os.close(fd)
    try:
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)




__all__ = [
    "_ppt_q",
    "_png_dimensions",
    "_ppt_slide_xml",
    "_ppt_slide_rels",
    "_ppt_new_package",
    "_ppt_write_new",
    "_ppt_append_slide",
]
