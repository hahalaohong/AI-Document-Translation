import os
import re
import json
import requests
from docx import Document
from pptx import Presentation
from openpyxl import load_workbook  # pyright: ignore[reportMissingModuleSource]
from copy import copy  # 用于单元格样式克隆
import PyPDF2  # pyright: ignore[reportMissingImports]
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import tempfile
import shutil

# BabelDOC 配置（优先使用）
BABELDOC_AVAILABLE = False
try:
    from babeldoc.translator.translator import OpenAITranslator
    from babeldoc.format.pdf.translation_config import TranslationConfig, WatermarkOutputMode
    from babeldoc.format.pdf.high_level import do_translate
    from babeldoc.docvision.doclayout import DocLayoutModel
    from babeldoc.progress_monitor import ProgressMonitor
    from babeldoc.assets.assets import warmup as babeldoc_warmup
    BABELDOC_AVAILABLE = True
    print("✅ BabelDOC 已加载")
except ImportError as e:
    print(f"提示: BabelDOC 未安装: {e}")

# 硅基流动 API 配置（与 BabelDOC 共享）
# 注意：这些环境变量仅作为默认值兜底，实际配置从 LLMConfigManager 动态读取
SILICONFLOW_API_KEY = os.environ.get('SILICONFLOW_API_KEY', '')
SILICONFLOW_BASE_URL = os.environ.get('SILICONFLOW_BASE_URL', 'https://api.siliconflow.cn/v1')
SILICONFLOW_MODEL = os.environ.get('SILICONFLOW_MODEL', 'Qwen/Qwen2.5-72B-Instruct')

# 导入 LLM 配置管理器（动态配置）
from llm_config_manager import LLMConfigManager
_llm_config_manager = LLMConfigManager()

# PDFMathTranslate API 配置（备选）
PDF2ZH_API_URL = os.environ.get('PDF2ZH_API_URL', 'http://pdf2zh:11008')
PDF2ZH_AVAILABLE = bool(PDF2ZH_API_URL) and not BABELDOC_AVAILABLE  # 仅在 BabelDOC 不可用时使用

# 尝试导入 PyMuPDF (fitz)，用于完美保留PDF格式
try:
    import fitz  # PyMuPDF
    PYMUPDF_AVAILABLE = True
except ImportError:
    PYMUPDF_AVAILABLE = False
    print("警告: PyMuPDF 未安装，PDF翻译将使用备用方案")

# 尝试导入 reportlab，如果未安装则使用备用方案
try:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT, TA_JUSTIFY
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False
    print("警告: reportlab 未安装，PDF翻译将使用备用方案（仅提取文本）")

# 尝试导入 OCR 相关库
# 注意：PaddleOCR初始化非常慢且内存消耗大，在Docker中暂时禁用
PADDLEOCR_AVAILABLE = False
paddle_ocr = None
OCR_AVAILABLE = False

# 暂时禁用PaddleOCR（启动慢+内存消耗大）
# 大多数PDF有原生文本层，不需要OCR
DISABLE_PADDLEOCR = True

if not DISABLE_PADDLEOCR:
    try:
        from paddleocr import PaddleOCR
        paddle_ocr = PaddleOCR(lang='ch')
        PADDLEOCR_AVAILABLE = True
        OCR_AVAILABLE = True
        print("✅ PaddleOCR 已加载")
    except Exception as e:
        print(f"提示: PaddleOCR 初始化失败: {e}")

# 使用pytesseract作为轻量级备选
if not PADDLEOCR_AVAILABLE:
    try:
        import pytesseract
        from PIL import Image
        OCR_AVAILABLE = True
        
        # 尝试自动配置Tesseract路径（macOS常见路径）
        import os
        tesseract_paths = [
            '/opt/homebrew/bin/tesseract',  # Apple Silicon Mac
            '/usr/local/bin/tesseract',      # Intel Mac
            '/opt/homebrew/opt/tesseract/bin/tesseract',  # Homebrew安装路径
            '/usr/bin/tesseract',  # Linux
        ]
        for path in tesseract_paths:
            if os.path.exists(path):
                pytesseract.pytesseract.tesseract_cmd = path
                print(f"✅ 已配置Tesseract路径: {path}")
                break
    except ImportError:
        OCR_AVAILABLE = False
        print("警告: OCR库未安装，图片和扫描内容无法识别。请安装: pip install paddleocr 或 pytesseract Pillow")
    except Exception as e:
        OCR_AVAILABLE = False
        print(f"警告: OCR库配置失败: {e}")
else:
    # PaddleOCR可用时也导入PIL（用于图像处理）
    try:
        from PIL import Image
    except ImportError:
        pass

class DocumentTranslator:
    def __init__(self):
        # LLM API 配置 - 从配置管理器动态读取
        self.progress_callback = None  # 进度回调函数
    
    def _get_llm_config(self):
        """获取最新的 LLM 配置"""
        return _llm_config_manager.get_config()
    
    def _get_api_url(self):
        """获取完整的 API URL"""
        return _llm_config_manager.get_api_url()
    
    def _get_api_key(self):
        """获取 API Key"""
        return _llm_config_manager.get_api_key()
    
    def _get_model(self):
        """获取模型名称"""
        return _llm_config_manager.get_model()
    
    def set_progress_callback(self, callback):
        """设置进度回调函数"""
        self.progress_callback = callback
    
    def _update_progress(self, progress, message):
        """更新进度"""
        if self.progress_callback:
            self.progress_callback(progress, message)
    
    def _split_text_by_length(self, text, max_length=4000):
        """将长文本按长度分割，尽量在段落边界分割"""
        if len(text) <= max_length:
            return [text]
        
        chunks = []
        # 先尝试按段落分割（\n\n）
        paragraphs = text.split('\n\n')
        current_chunk = []
        current_length = 0
        
        for para in paragraphs:
            para_len = len(para)
            if current_length + para_len > max_length and current_chunk:
                # 保存当前块
                chunks.append('\n\n'.join(current_chunk))
                current_chunk = [para]
                current_length = para_len
            elif para_len > max_length:
                # 单段过长，按句子分割
                if current_chunk:
                    chunks.append('\n\n'.join(current_chunk))
                    current_chunk = []
                    current_length = 0
                # 按句号、问号、感叹号分割
                sentences = re.split(r'([.!?。！？]\s*)', para)
                sentence_parts = []
                for i in range(0, len(sentences), 2):
                    if i + 1 < len(sentences):
                        sentence_parts.append(sentences[i] + sentences[i+1])
                    elif i < len(sentences):
                        sentence_parts.append(sentences[i])
                
                for sent in sentence_parts:
                    sent_len = len(sent)
                    if current_length + sent_len > max_length and current_chunk:
                        chunks.append('\n\n'.join(current_chunk))
                        current_chunk = [sent]
                        current_length = sent_len
                    else:
                        current_chunk.append(sent)
                        current_length += sent_len
            else:
                current_chunk.append(para)
                current_length += para_len + 2  # +2 for \n\n
        
        if current_chunk:
            chunks.append('\n\n'.join(current_chunk))
        
        return chunks if chunks else [text]
    
    def _register_fonts_if_needed(self, doc):
        """注册支持中文、日文、英文的字体，返回字体文件路径字典
        优化：使用 macOS 系统字体，确保中日文字符正确显示
        """
        registered_fonts = {}  # {语言: {'fontname': '...', 'fontfile': '...'}}
        
        # macOS 系统字体路径（按优先级排序，优先使用支持完整 CJK 字符集的字体）
        # 关键：使用 .ttf 格式优先，.ttc 格式需要指定字体索引
        font_paths = [
            # Arial Unicode - 支持最广泛的多语言字符（推荐首选）
            '/System/Library/Fonts/Supplemental/Arial Unicode.ttf',
            # 华文黑体 - macOS 内置，支持中日文
            '/System/Library/Fonts/STHeiti Light.ttc',
            '/System/Library/Fonts/STHeiti Medium.ttc',
            # 冬青黑体 - macOS 内置，支持中日文
            '/System/Library/Fonts/Hiragino Sans GB.ttc',
        ]
        
        # 尝试注册字体
        for font_path in font_paths:
            if os.path.exists(font_path):
                try:
                    # 对于 .ttc 文件，尝试使用第一个字体
                    font = fitz.Font(fontfile=font_path)
                    
                    # 生成唯一的字体名称
                    if 'Arial' in font_path:
                        fontname = 'ArialUnicode'
                    elif 'Heiti' in font_path:
                        fontname = 'STHeiti'
                    elif 'Hiragino' in font_path:
                        fontname = 'HiraginoSans'
                    else:
                        fontname = 'CJKFont'
                    
                    # 不在这里注册字体，而是保存字体信息供后续使用
                    # 因为在每个页面插入文本时需要单独注册
                    font_info = {'fontname': fontname, 'fontfile': font_path, 'fontbuffer': None}
                    registered_fonts['chinese'] = font_info
                    registered_fonts['japanese'] = font_info
                    registered_fonts['english'] = font_info
                    print(f"  ✅ 找到可用字体: {fontname} (路径: {font_path})")
                    break
                except Exception as e:
                    print(f"  ⚠️ 字体加载失败 {font_path}: {e}")
                    continue
        
        # 如果没有找到系统字体，尝试使用 PyMuPDF 内置字体
        if not registered_fonts:
            print("  ⚠️ 未找到系统字体，尝试使用 PyMuPDF 内置字体...")
            try:
                # PyMuPDF 内置的 CJK 字体
                font_info = {'fontname': 'china-s', 'fontfile': None, 'fontbuffer': None, 'builtin': True}
                registered_fonts['chinese'] = font_info
                registered_fonts['japanese'] = {'fontname': 'japan', 'fontfile': None, 'fontbuffer': None, 'builtin': True}
                registered_fonts['english'] = {'fontname': 'helv', 'fontfile': None, 'fontbuffer': None, 'builtin': True}
                print("  ✅ 使用 PyMuPDF 内置 CJK 字体")
            except Exception as e:
                print(f"  ⚠️ 内置字体也不可用: {e}")
                # 最后备选
                registered_fonts['chinese'] = {'fontname': 'helv', 'fontfile': None, 'fontbuffer': None, 'builtin': True}
                registered_fonts['japanese'] = {'fontname': 'helv', 'fontfile': None, 'fontbuffer': None, 'builtin': True}
                registered_fonts['english'] = {'fontname': 'helv', 'fontfile': None, 'fontbuffer': None, 'builtin': True}
        
        return registered_fonts
    
    def _detect_text_language(self, text):
        """检测文本语言（简单检测：中文、日文、英文）"""
        # 简单检测：如果包含中文字符，返回 'chinese'
        # 如果包含日文字符，返回 'japanese'
        # 否则返回 'english'
        import re
        
        # 检测中文字符（CJK统一汉字）
        if re.search(r'[\u4e00-\u9fff]', text):
            return 'chinese'
        # 检测日文字符（平假名、片假名、汉字）
        if re.search(r'[\u3040-\u309f\u30a0-\u30ff]', text):
            return 'japanese'
        return 'english'
    
    def _bbox_overlaps(self, bbox1, bbox2, margin=5):
        """检测两个 bbox 是否重叠（带容差）
        
        Args:
            bbox1: 第一个边界框 [x0, y0, x1, y1]
            bbox2: 第二个边界框 [x0, y0, x1, y1]
            margin: 容差值，即使不直接重叠但距离小于此值也视为重叠
        
        Returns:
            bool: 是否重叠
        """
        # 检查 x 方向是否重叠
        x_overlap = not (bbox1[2] + margin < bbox2[0] or bbox2[2] + margin < bbox1[0])
        # 检查 y 方向是否重叠
        y_overlap = not (bbox1[3] + margin < bbox2[1] or bbox2[3] + margin < bbox1[1])
        return x_overlap and y_overlap
    
    def _merge_overlapping_bboxes(self, bboxes):
        """合并重叠的 bbox 列表，返回合并后的 bbox
        
        Args:
            bboxes: bbox 列表 [[x0, y0, x1, y1], ...]
        
        Returns:
            合并后的 bbox [x0, y0, x1, y1]
        """
        if not bboxes:
            return None
        
        x0 = min(b[0] for b in bboxes)
        y0 = min(b[1] for b in bboxes)
        x1 = max(b[2] for b in bboxes)
        y1 = max(b[3] for b in bboxes)
        
        return [x0, y0, x1, y1]
    
    def _merge_all_overlapping_rects(self, rects, margin=5):
        """合并所有重叠的矩形区域（递归合并直到没有重叠）
        
        Args:
            rects: 矩形列表 [[x0, y0, x1, y1], ...]
            margin: 容差值，距离小于此值的矩形视为重叠
        
        Returns:
            合并后的矩形列表
        """
        if not rects:
            return []
        
        # 复制列表以避免修改原列表
        remaining = [list(r) for r in rects]
        merged = []
        
        while remaining:
            current = remaining.pop(0)
            
            # 找出所有与当前矩形重叠的矩形
            changed = True
            while changed:
                changed = False
                new_remaining = []
                for rect in remaining:
                    if self._bbox_overlaps(current, rect, margin):
                        # 合并到当前矩形
                        current = self._merge_overlapping_bboxes([current, rect])
                        changed = True
                    else:
                        new_remaining.append(rect)
                remaining = new_remaining
            
            merged.append(current)
        
        return merged
    
    def _clean_japanese_from_translation(self, text, target_lang):
        """清理翻译结果中残留的日文字符
        
        当目标语言是中文时，将日文假名转换为对应的中文或删除
        """
        if target_lang not in ['zh', 'zh-CN', 'zh-TW', 'chinese']:
            return text
        
        # 日文假名到中文的映射（常见的单字符翻译失败情况）
        kana_to_chinese = {
            # 平假名 - 完整列表
            'あ': '啊', 'い': '伊', 'う': '乌', 'え': '诶', 'お': '哦',
            'か': '卡', 'き': '基', 'く': '库', 'け': '可', 'こ': '科',
            'さ': '萨', 'し': '西', 'す': '苏', 'せ': '塞', 'そ': '索',
            'た': '塔', 'ち': '奇', 'つ': '兹', 'て': '特', 'と': '托',
            'な': '纳', 'に': '尼', 'ぬ': '努', 'ね': '内', 'の': '的',
            'は': '哈', 'ひ': '希', 'ふ': '夫', 'へ': '黑', 'ほ': '候',
            'ま': '马', 'み': '米', 'む': '姆', 'め': '梅', 'も': '莫',
            'や': '亚', 'ゆ': '尤', 'よ': '由',
            'ら': '拉', 'り': '利', 'る': '鲁', 'れ': '雷', 'ろ': '罗',
            'わ': '瓦', 'を': '', 'ん': '恩',
            'が': '嘎', 'ぎ': '吉', 'ぐ': '古', 'げ': '格', 'ご': '戈',
            'ざ': '扎', 'じ': '吉', 'ず': '兹', 'ぜ': '泽', 'ぞ': '佐',
            'だ': '达', 'ぢ': '吉', 'づ': '兹', 'で': '德', 'ど': '多',
            'ば': '巴', 'び': '比', 'ぶ': '布', 'べ': '贝', 'ぼ': '博',
            'ぱ': '帕', 'ぴ': '皮', 'ぷ': '普', 'ぺ': '佩', 'ぽ': '坡',
            # 片假名 - 完整列表  
            'ア': '阿', 'イ': '伊', 'ウ': '乌', 'エ': '诶', 'オ': '哦',
            'カ': '卡', 'キ': '基', 'ク': '库', 'ケ': '可', 'コ': '科',
            'サ': '萨', 'シ': '西', 'ス': '苏', 'セ': '塞', 'ソ': '索',
            'タ': '塔', 'チ': '奇', 'ツ': '兹', 'テ': '特', 'ト': '托',
            'ナ': '纳', 'ニ': '尼', 'ヌ': '努', 'ネ': '内', 'ノ': '的',
            'ハ': '哈', 'ヒ': '希', 'フ': '夫', 'ヘ': '黑', 'ホ': '候',
            'マ': '马', 'ミ': '米', 'ム': '姆', 'メ': '梅', 'モ': '莫',
            'ヤ': '亚', 'ユ': '尤', 'ヨ': '由',
            'ラ': '拉', 'リ': '利', 'ル': '鲁', 'レ': '雷', 'ロ': '罗',
            'ワ': '瓦', 'ヲ': '', 'ン': '恩',
            'ガ': '嘎', 'ギ': '吉', 'グ': '古', 'ゲ': '格', 'ゴ': '戈',
            'ザ': '扎', 'ジ': '吉', 'ズ': '兹', 'ゼ': '泽', 'ゾ': '佐',
            'ダ': '达', 'ヂ': '吉', 'ヅ': '兹', 'デ': '德', 'ド': '多',
            'バ': '巴', 'ビ': '比', 'ブ': '布', 'ベ': '贝', 'ボ': '博',
            'パ': '帕', 'ピ': '皮', 'プ': '普', 'ペ': '佩', 'ポ': '坡',
        }
        
        # 检测是否包含日文假名
        import re
        if not re.search(r'[\u3040-\u309f\u30a0-\u30ff]', text):
            return text
        
        # 如果翻译结果主要是日文（超过30%是假名），说明翻译失败
        total_chars = len(text)
        kana_chars = len(re.findall(r'[\u3040-\u309f\u30a0-\u30ff]', text))
        
        if total_chars > 0 and kana_chars / total_chars > 0.3:
            # 翻译可能失败，尝试逐字符替换
            result = []
            for char in text:
                if char in kana_to_chinese:
                    result.append(kana_to_chinese[char])
                elif re.match(r'[\u3040-\u309f\u30a0-\u30ff]', char):
                    # 其他假名，保留空字符串（删除）
                    pass
                else:
                    result.append(char)
            return ''.join(result)
        else:
            # 只替换单个假名
            for kana, chinese in kana_to_chinese.items():
                text = text.replace(kana, chinese)
            return text
    
    def _merge_line_spans(self, line_spans):
        """合并同一行的文本spans为一个整体
        
        策略：将同一行的所有span合并，使用行的整体bbox和统一的字体大小
        这样可以避免文本碎片化，保持排版一致性
        
        Args:
            line_spans: 同一行的span列表
        
        Returns:
            合并后的span字典
        """
        if not line_spans:
            return None
        
        if len(line_spans) == 1:
            return line_spans[0]
        
        # 合并文本
        merged_text = ''.join(span["text"] for span in line_spans)
        
        # 计算合并后的bbox（行的整体边界）
        x0 = min(span["bbox"][0] for span in line_spans)
        y0 = min(span["bbox"][1] for span in line_spans)
        x1 = max(span["bbox"][2] for span in line_spans)
        y1 = max(span["bbox"][3] for span in line_spans)
        
        # 使用加权平均计算字体大小（按文本长度加权）
        total_len = sum(len(span["text"]) for span in line_spans)
        if total_len > 0:
            weighted_size = sum(span.get("size", 12) * len(span["text"]) for span in line_spans) / total_len
        else:
            weighted_size = line_spans[0].get("size", 12)
        
        # 使用第一个span的其他属性
        merged_span = {
            "text": merged_text,
            "bbox": [x0, y0, x1, y1],
            "size": weighted_size,
            "font": line_spans[0].get("font", "helv"),
            "color": line_spans[0].get("color", 0),
            "flags": line_spans[0].get("flags", 0),
            "is_merged": True,  # 标记为合并的span
            "original_spans": line_spans  # 保留原始span信息
        }
        
        return merged_span
    
    def _translate_pdf_with_pymupdf(self, filepath, source_lang, target_lang, output_path):
        """使用 PyMuPDF 翻译PDF，完美保留原格式
        
        优化策略：
        1. 按行合并文本块，避免碎片化
        2. 使用insert_textbox支持自动换行
        3. 保持原始字体大小，不过度缩小
        4. 精确计算文本位置
        """
        if not PYMUPDF_AVAILABLE:
            raise ImportError("PyMuPDF 未安装，无法使用此方法")
        
        self._update_progress(20, '正在使用 PyMuPDF 分析PDF文档...')
        doc = fitz.open(filepath)
        total_pages = len(doc)
        print(f"PDF文档共 {total_pages} 页")
        
        # 注册支持中文、日文、英文的字体
        print("正在注册字体...")
        registered_fonts = self._register_fonts_if_needed(doc)
        
        self._update_progress(25, f'正在提取PDF文档文本，共 {total_pages} 页...')
        
        # 收集所有文本及其位置和格式信息（包括OCR识别的文本）
        all_text_spans = []  # 存储 (页面索引, span字典) 的列表
        all_texts = []  # 存储纯文本，用于翻译
        
        # 新增：收集每页所有文本（包括纯英文），用于检测重叠区域
        page_all_spans = {}  # {页面索引: [所有span列表]}
        
        for page_num in range(total_pages):
            progress = 25 + int((page_num / total_pages) * 10) if total_pages > 0 else 25
            self._update_progress(progress, f'正在提取第 {page_num + 1}/{total_pages} 页文本...')
            
            page = doc[page_num]
            page_all_spans[page_num] = []  # 初始化该页的所有span列表
            
            # 第一步：提取原有文本层（可直接选择的文本）
            # 优化：按行收集并合并span，避免文本碎片化
            text_dict = page.get_text("dict")
            
            for block in text_dict["blocks"]:
                if "lines" in block:  # 文本块
                    for line in block["lines"]:
                        # 收集同一行的所有span
                        line_spans_to_translate = []  # 需要翻译的span
                        line_all_spans = []  # 所有span（包括纯英文）
                        
                        for span in line["spans"]:
                            text = span["text"].strip()
                            if text:
                                line_all_spans.append(span)
                                # 记录所有文本（包括纯英文），用于检测重叠
                                page_all_spans[page_num].append(span)
                                
                                # 只将非纯英文/数字的文本加入翻译列表
                                if not self._is_english_or_number_only(text):
                                    line_spans_to_translate.append(span)
                        
                        # 如果这一行有需要翻译的文本，合并后加入列表
                        if line_spans_to_translate:
                            # 策略：如果行中大部分文本需要翻译，合并整行
                            # 否则单独处理每个span
                            translate_ratio = len(line_spans_to_translate) / max(len(line_all_spans), 1)
                            
                            if translate_ratio >= 0.5 and len(line_spans_to_translate) > 1:
                                # 合并这一行的所有需要翻译的span
                                merged_span = self._merge_line_spans(line_spans_to_translate)
                                if merged_span:
                                    all_text_spans.append((page_num, merged_span))
                                    all_texts.append(merged_span["text"])
                            else:
                                # 单独处理每个span
                                for span in line_spans_to_translate:
                                    all_text_spans.append((page_num, span))
                                    all_texts.append(span["text"])
            
            # 提取表单字段和注释中的文本（图形框中的文字可能是表单字段）
            try:
                # 获取页面中的所有widgets（表单字段）
                widgets = page.widgets()
                for widget in widgets:
                    if widget.field_type_string == "text":
                        widget_text = widget.field_value
                        if widget_text and not self._is_english_or_number_only(widget_text):
                            # 创建span信息用于表单字段
                            rect = widget.rect
                            widget_span = {
                                "text": widget_text,
                                "bbox": [rect.x0, rect.y0, rect.x1, rect.y1],
                                "size": 12,  # 默认字号
                                "font": "helv",
                                "color": 0,  # 默认黑色
                                "flags": 0,
                                "is_widget": True  # 标记为表单字段
                            }
                            all_text_spans.append((page_num, widget_span))
                            all_texts.append(widget_text)
                            print(f"  [第 {page_num + 1} 页] 发现表单字段文本: {widget_text[:30]}...")
            except Exception as e:
                if page_num == 0:  # 只打印第一页的错误
                    print(f"  ⚠️ 提取表单字段失败: {e}")
            
            # 第二步：OCR识别图片和扫描内容中的文字（包括图形框中的文字）
            # 关键：始终尝试OCR，特别是对于可能包含图形框文字的页面
            # 检查页面是否有图像（无法选择的文字可能是图片或图形框中的文字）
            image_list = page.get_images()
            page_text = page.get_text("text")  # 获取原生文本层文本
            
            # 改进：始终尝试OCR，特别是对于可能包含图形框文字的页面
            # 如果原生文本很少（<200字符），或者有图像，都尝试OCR
            if OCR_AVAILABLE:
                should_use_ocr = len(page_text.strip()) < 200 or len(image_list) > 0
                # 注意：PaddleOCR内存消耗大，在Docker容器中容易导致OOM
                # 仅在原生文本极少时才尝试OCR，且优先使用轻量级方案
                if should_use_ocr and len(page_text.strip()) < 50:
                    try:
                        self._update_progress(progress + 2, f'正在OCR识别第 {page_num + 1}/{total_pages} 页图片文字...')
                        
                        # 暂时禁用PaddleOCR（内存消耗过大，容易导致OOM）
                        # 改用PyMuPDF内置OCR或跳过
                        use_paddleocr = False  # 设为False禁用PaddleOCR
                        
                        if use_paddleocr and PADDLEOCR_AVAILABLE and paddle_ocr is not None:
                            try:
                                # 渲染页面为图像（300 DPI，保持清晰度）
                                pix = page.get_pixmap(matrix=fitz.Matrix(300/72, 300/72))
                                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                                
                                # 转换为numpy数组供PaddleOCR使用
                                import numpy as np
                                img_array = np.array(img)
                                
                                # 使用PaddleOCR识别（新版API使用predict方法）
                                try:
                                    ocr_result = paddle_ocr.predict(img_array)
                                except AttributeError:
                                    # 兼容旧版API
                                    ocr_result = paddle_ocr.ocr(img_array)
                                
                                # 处理新版PaddleOCR 3.x返回格式
                                if ocr_result and len(ocr_result) > 0:
                                    result_dict = ocr_result[0] if isinstance(ocr_result[0], dict) else None
                                    
                                    if result_dict:
                                        # 新版格式：字典包含rec_texts, rec_scores, rec_polys
                                        rec_texts = result_dict.get('rec_texts', [])
                                        rec_scores = result_dict.get('rec_scores', [])
                                        rec_polys = result_dict.get('rec_polys', [])
                                        
                                        for i, text in enumerate(rec_texts):
                                            text = text.strip() if text else ''
                                            confidence = rec_scores[i] if i < len(rec_scores) else 0.5
                                            poly = rec_polys[i] if i < len(rec_polys) else None
                                            
                                            if text and confidence > 0.5 and not self._is_english_or_number_only(text):
                                                # 从多边形坐标计算bbox
                                                if poly is not None and len(poly) >= 4:
                                                    # 图像是300DPI，PDF是72DPI
                                                    scale = 72 / 300
                                                    xs = [p[0] for p in poly]
                                                    ys = [p[1] for p in poly]
                                                    x0 = min(xs) * scale
                                                    y0 = min(ys) * scale
                                                    x1 = max(xs) * scale
                                                    y1 = max(ys) * scale
                                                else:
                                                    continue
                                                
                                                # 检查是否与已有文本重复
                                                is_duplicate = False
                                                for existing_idx, (existing_page_num, existing_span) in enumerate(all_text_spans):
                                                    if existing_page_num == page_num:
                                                        existing_text = all_texts[existing_idx]
                                                        existing_bbox = existing_span.get("bbox", [0, 0, 0, 0])
                                                        if text == existing_text or (abs(x0 - existing_bbox[0]) < 10 and abs(y0 - existing_bbox[1]) < 10):
                                                            is_duplicate = True
                                                            break
                                                
                                                if not is_duplicate:
                                                    font_size = max((y1 - y0) * 0.8, 10)
                                                    ocr_span = {
                                                        "text": text,
                                                        "bbox": [x0, y0, x1, y1],
                                                        "size": font_size,
                                                        "font": "helv",
                                                        "color": 0,
                                                        "flags": 0,
                                                        "is_ocr": True
                                                    }
                                                    all_text_spans.append((page_num, ocr_span))
                                                    all_texts.append(text)
                                                    print(f"  [PaddleOCR] 第 {page_num + 1} 页识别到: {text[:30]}... (置信度: {confidence:.2f})")
                                    else:
                                        # 兼容旧版格式：[[box, (text, confidence)], ...]
                                        for line in ocr_result[0] if ocr_result[0] else []:
                                            if isinstance(line, (list, tuple)) and len(line) >= 2:
                                                box = line[0]
                                                text = line[1][0].strip() if isinstance(line[1], (list, tuple)) else str(line[1]).strip()
                                                confidence = line[1][1] if isinstance(line[1], (list, tuple)) and len(line[1]) > 1 else 0.5
                                                
                                                if text and confidence > 0.5 and not self._is_english_or_number_only(text):
                                                    scale = 72 / 300
                                                    x0 = min(box[0][0], box[3][0]) * scale
                                                    y0 = min(box[0][1], box[1][1]) * scale
                                                    x1 = max(box[1][0], box[2][0]) * scale
                                                    y1 = max(box[2][1], box[3][1]) * scale
                                                    
                                                    is_duplicate = False
                                                    for existing_idx, (existing_page_num, existing_span) in enumerate(all_text_spans):
                                                        if existing_page_num == page_num:
                                                            existing_text = all_texts[existing_idx]
                                                            existing_bbox = existing_span.get("bbox", [0, 0, 0, 0])
                                                            if text == existing_text or (abs(x0 - existing_bbox[0]) < 10 and abs(y0 - existing_bbox[1]) < 10):
                                                                is_duplicate = True
                                                                break
                                                    
                                                    if not is_duplicate:
                                                        font_size = max((y1 - y0) * 0.8, 10)
                                                        ocr_span = {
                                                            "text": text,
                                                            "bbox": [x0, y0, x1, y1],
                                                            "size": font_size,
                                                            "font": "helv",
                                                            "color": 0,
                                                            "flags": 0,
                                                            "is_ocr": True
                                                        }
                                                        all_text_spans.append((page_num, ocr_span))
                                                        all_texts.append(text)
                                                        print(f"  [PaddleOCR] 第 {page_num + 1} 页识别到: {text[:30]}... (置信度: {confidence:.2f})")
                            except Exception as paddle_e:
                                print(f"  ⚠️ PaddleOCR识别失败: {paddle_e}，尝试其他方法")
                        
                        # 如果PaddleOCR不可用或失败，尝试PyMuPDF内置OCR
                        elif not PADDLEOCR_AVAILABLE:
                            # 获取OCR语言代码
                            ocr_lang = "eng"
                            if source_lang == "zh" or source_lang == "auto":
                                ocr_lang = "chi_sim+eng"
                            elif source_lang == "ja":
                                ocr_lang = "jpn+eng"
                            
                            try:
                                # PyMuPDF 1.18+ 支持 get_textpage_ocr
                                textpage_ocr = page.get_textpage_ocr(full=False, language=ocr_lang)
                                if textpage_ocr:
                                    ocr_dict = textpage_ocr.extractDICT()
                                    
                                    for block in ocr_dict.get("blocks", []):
                                        if "lines" in block:
                                            for line in block["lines"]:
                                                for span in line["spans"]:
                                                    text = span["text"].strip()
                                                    if text and not self._is_english_or_number_only(text):
                                                        bbox = span.get("bbox", [0, 0, 0, 0])
                                                        is_duplicate = False
                                                        for existing_idx, (existing_page_num, existing_span) in enumerate(all_text_spans):
                                                            if existing_page_num == page_num:
                                                                existing_text = all_texts[existing_idx]
                                                                existing_bbox = existing_span.get("bbox", [0, 0, 0, 0])
                                                                if text == existing_text or (abs(bbox[0] - existing_bbox[0]) < 5 and abs(bbox[1] - existing_bbox[1]) < 5):
                                                                    is_duplicate = True
                                                                    break
                                                        
                                                        if not is_duplicate:
                                                            if "size" not in span:
                                                                span["size"] = 12
                                                            if "color" not in span:
                                                                span["color"] = 0
                                                            if "font" not in span:
                                                                span["font"] = "helv"
                                                            
                                                            all_text_spans.append((page_num, span))
                                                            all_texts.append(text)
                                                            print(f"  [PyMuPDF-OCR] 第 {page_num + 1} 页识别到: {text[:30]}...")
                            except Exception as ocr_e:
                                if "get_textpage_ocr" not in str(ocr_e):
                                    print(f"  ⚠️ PyMuPDF OCR失败: {ocr_e}")
                    except Exception as e:
                        print(f"  ⚠️ OCR识别失败: {e}，继续使用原有文本")
        
        if not all_texts:
            print("未发现需要翻译的文本内容")
            # 使用压缩参数保存（防止体积暴增）
            # clean=False: 保留所有字体资源，防止字体丢失
            doc.save(output_path, garbage=4, deflate=True, clean=False)
            doc.close()
            self._update_progress(95, '文件保存完成（无文本）')
            return
        
        print(f"PDF文档共收集到 {len(all_texts)} 个文本块需要翻译")
        self._update_progress(35, f'收集到 {len(all_texts)} 个文本块，开始翻译...')
        
        # 批量翻译所有文本
        translated_texts = self.translate_texts_batch(all_texts, source_lang, target_lang)
        
        # 后处理：清理翻译结果中残留的日文字符
        translated_texts = [self._clean_japanese_from_translation(t, target_lang) for t in translated_texts]
        
        print(f"翻译完成，共 {len(translated_texts)} 个文本块")
        self._update_progress(75, '翻译完成，正在应用翻译结果到PDF...')
        
        # 按页面组织文本替换操作，使用更详细的信息
        # 保存原文长度用于比较（检测文本长度变化）
        original_texts_map = {idx: text for idx, text in enumerate(all_texts)}
        
        page_operations = {}  # {页面索引: [(rect, translated_text, original_text, font_size, font_name, color, flags, bbox), ...]}
        
        for idx, ((page_num, span), translated_text) in enumerate(zip(all_text_spans, translated_texts)):
            if page_num not in page_operations:
                page_operations[page_num] = []
            
            # 获取文本的边界框和格式信息
            bbox = span["bbox"]  # [x0, y0, x1, y1]
            font_size = span.get("size", 11)
            font_name = span.get("font", "helv")
            color = span.get("color", 0)  # 颜色值（RGB整数）
            flags = span.get("flags", 0)  # 字体标志（粗体、斜体等）
            original_text = original_texts_map.get(idx, "")
            
            # 创建矩形用于删除原文本（使用精确bbox，不扩大范围，避免覆盖图形框）
            # 关键：使用精确bbox，不扩大margin，避免覆盖图形框中的文字
            rect = fitz.Rect(bbox[0], bbox[1], bbox[2], bbox[3])  # 使用精确bbox
            page_operations[page_num].append((rect, translated_text, original_text, font_size, font_name, color, flags, bbox))
        
        # 对每一页应用翻译结果
        for page_num in range(total_pages):
            if page_num in page_operations:
                page = doc[page_num]
                operations = page_operations[page_num]
                
                # 关键修复：确保当前页面也注册了字体（重要：每页都需要注册字体才能使用）
                if page_num > 0:  # 第一页已经注册过了
                    for lang, font_info in registered_fonts.items():
                        if not isinstance(font_info, dict):
                            continue
                        fontname = font_info.get('fontname')
                        fontfile = font_info.get('fontfile')
                        fontbuffer = font_info.get('fontbuffer')
                        
                        try:
                            # 在每个页面注册字体（确保字体在所有页面都可用）
                            if fontbuffer is True:  # 标记为True表示需要重新创建cjk字体
                                # 使用fontbuffer注册（必须重新创建字体对象）
                                cjk_font = fitz.Font("cjk")
                                page.insert_font(fontname=fontname, fontbuffer=cjk_font.buffer)
                            elif fontfile and os.path.exists(fontfile):
                                # 使用fontfile注册（推荐方式，更可靠）
                                page.insert_font(fontname=fontname, fontfile=fontfile)
                        except Exception as e:
                            if page_num == 1:  # 只打印第一页的错误，避免日志过多
                                print(f"  ⚠️ 在第 {page_num + 1} 页注册字体失败: {e}")
                
                # 关键修复：使用 redaction 功能真正删除原文本，而不是用白色覆盖
                # 这样可以避免白底问题，同时保持原文档的背景色
                
                # 获取当前页面所有文本的 bbox（用于检测重叠）
                all_spans_on_page = page_all_spans.get(page_num, [])
                
                # 获取页面中的图形对象（paths/drawings），避免redaction影响图形
                # 关键：检测图形边界框，防止文字redaction误删图形
                try:
                    page_paths = page.get_drawings()
                    graphic_rects = []
                    for path in page_paths:
                        if 'rect' in path:
                            graphic_rects.append(path['rect'])
                except Exception as e:
                    graphic_rects = []
                    if page_num == 0:
                        print(f"  ⚠️ 获取图形对象失败: {e}")
                
                # 收集所有需要 redact 的区域（先收集，后合并，避免遗漏）
                all_redact_rects = []
                
                # 第一步：收集所有需要删除的文本区域
                # 关键修复：使用更保守的margin(1)，精确匹配文本区域，避免误删相邻文字
                for rect, _, _, _, _, _, _, original_bbox in operations:
                    # 找出与当前 bbox 重叠的所有其他文本 bbox
                    overlapping_bboxes = [list(original_bbox)]
                    
                    # 使用极小margin(1)只检测真正重叠的文本，防止误删
                    for span in all_spans_on_page:
                        span_bbox = span.get("bbox", [])
                        if span_bbox and self._bbox_overlaps(original_bbox, span_bbox, margin=1):
                            # 检查是否是同一个 bbox（避免重复添加自己）
                            if list(span_bbox) != list(original_bbox):
                                overlapping_bboxes.append(list(span_bbox))
                    
                    # 合并所有重叠的 bbox，不扩展
                    merged_bbox = self._merge_overlapping_bboxes(overlapping_bboxes)
                    # 微小扩展redact区域(0.3像素)，只覆盖边缘锯齿
                    merged_bbox[0] -= 0.3  # x0
                    merged_bbox[1] -= 0.3  # y0
                    merged_bbox[2] += 0.3  # x1
                    merged_bbox[3] += 0.3  # y1
                    
                    # 检查redact区域是否与图形重叠，如果重叠则收缩redact区域
                    is_overlapping_graphic = False
                    for graphic_rect in graphic_rects:
                        # 检查是否与图形边界框重叠
                        # 使用小margin(1)来检测接近图形的文字
                        graphic_bbox = [graphic_rect.x0, graphic_rect.y0, 
                                      graphic_rect.x1, graphic_rect.y1]
                        if self._bbox_overlaps(merged_bbox, graphic_bbox, margin=1):
                            is_overlapping_graphic = True
                            break
                    
                    # 如果与图形重叠，使用精确bbox，不扩展
                    if is_overlapping_graphic:
                        merged_bbox = list(original_bbox)
                    
                    all_redact_rects.append(merged_bbox)
                
                # 第二步：合并所有重叠的 redact 区域，避免重复删除
                # 使用更保守的合并策略(margin=2)，只合并真正相邻的区域，防止误删
                final_redact_rects = self._merge_all_overlapping_rects(all_redact_rects, margin=2)
                
                # 第三步：添加 redaction 注释
                for redact_bbox in final_redact_rects:
                    exact_rect = fitz.Rect(redact_bbox[0], redact_bbox[1], redact_bbox[2], redact_bbox[3])
                    # fill=False 表示不填充颜色，保持原背景
                    page.add_redact_annot(exact_rect, fill=False)
                
                # 应用所有 redaction（真正删除标记的内容）
                # 关键修复：使用 images=0 保留背景图像，避免白底问题
                # images=0 (PDF_REDACT_IMAGE_NONE): 不修改图像
                # images=1 (PDF_REDACT_IMAGE_REMOVE): 完全移除图像
                # images=2 (PDF_REDACT_IMAGE_PIXELS): 将图像像素设为白色（默认值，会导致白底）
                # graphics=0: 保留图形元素
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=0)
                
                # 第二步：在原位置插入翻译后的文本
                # 优化：使用insert_textbox支持自动换行，保持原始字体大小
                operations_sorted = sorted(operations, key=lambda x: (x[7][1], x[7][0]))  # 按bbox的y坐标排序
                
                for op_idx, (rect, translated_text, original_text, font_size, font_name, color, flags, original_bbox) in enumerate(operations_sorted):
                    # 转换颜色格式（从RGB整数转为RGB元组，保持原颜色）
                    if isinstance(color, int):
                        r = (color >> 16) & 0xFF
                        g = (color >> 8) & 0xFF
                        b = color & 0xFF
                        color_tuple = (r / 255.0, g / 255.0, b / 255.0)
                    else:
                        color_tuple = (0, 0, 0)  # 默认黑色
                    
                    text_rect = fitz.Rect(original_bbox[0], original_bbox[1], original_bbox[2], original_bbox[3])
                    
                    try:
                        # 选择字体
                        detected_lang = self._detect_text_language(translated_text)
                        font_info = registered_fonts.get(detected_lang, registered_fonts.get('chinese', {}))
                        selected_fontname = font_info.get('fontname', 'helv') if isinstance(font_info, dict) else 'helv'
                        selected_fontfile = font_info.get('fontfile', None) if isinstance(font_info, dict) else None
                        is_builtin = font_info.get('builtin', False) if isinstance(font_info, dict) else False
                        
                        # 计算bbox尺寸
                        bbox_width = text_rect.x1 - text_rect.x0
                        bbox_height = text_rect.y1 - text_rect.y0
                        
                        # 优化策略：保持原始字体大小，使用textbox自动换行
                        # 只有在文本过长无法换行时才缩小字体
                        adjusted_font_size = font_size
                        MIN_FONT_SIZE = 7.0  # 最小字体
                        
                        # 估算翻译后文本的单行宽度
                        char_width_cjk = font_size * 1.0  # CJK字符约等于字号
                        char_width_latin = font_size * 0.5  # 拉丁字符约为字号一半
                        
                        estimated_width = sum([
                            char_width_cjk if ord(c) > 127 else char_width_latin 
                            for c in translated_text
                        ])
                        
                        # 计算需要多少行（基于bbox宽度）
                        lines_needed = max(1, estimated_width / max(bbox_width, 1))
                        
                        # 如果需要的行数超过bbox高度能容纳的行数，才缩小字体
                        max_lines_in_bbox = max(1, bbox_height / (font_size * 1.3))  # 1.3是行高系数
                        
                        if lines_needed > max_lines_in_bbox * 1.5:
                            # 需要缩小字体以适应空间
                            # 计算缩放因子：目标是让文本能在扩展后的区域内显示
                            scale_factor = (max_lines_in_bbox * 1.2) / lines_needed
                            adjusted_font_size = max(font_size * scale_factor, MIN_FONT_SIZE, font_size * 0.75)
                        
                        # 创建扩展的文本框（向下扩展以容纳更多文本）
                        # 关键：保持x坐标不变，只扩展高度
                        expand_height = max(bbox_height * 0.5, font_size * 2)  # 至少扩展2行的高度
                        expanded_rect = fitz.Rect(
                            text_rect.x0,
                            text_rect.y0,
                            text_rect.x1,
                            min(text_rect.y1 + expand_height, page.rect.height - 5)
                        )
                        
                        # 优先使用insert_textbox（支持自动换行）
                        insert_success = False
                        
                        try:
                            if selected_fontfile and os.path.exists(selected_fontfile) and not is_builtin:
                                rc = page.insert_textbox(
                                    expanded_rect,
                                    translated_text,
                                    fontsize=adjusted_font_size,
                                    fontname=selected_fontname,
                                    fontfile=selected_fontfile,
                                    color=color_tuple,
                                    align=fitz.TEXT_ALIGN_LEFT
                                )
                            else:
                                rc = page.insert_textbox(
                                    expanded_rect,
                                    translated_text,
                                    fontsize=adjusted_font_size,
                                    fontname=selected_fontname,
                                    color=color_tuple,
                                    align=fitz.TEXT_ALIGN_LEFT
                                )
                            
                            # rc < 0 表示文本溢出，尝试进一步缩小字体
                            if rc < 0 and adjusted_font_size > MIN_FONT_SIZE:
                                # 缩小字体重试
                                retry_font_size = max(adjusted_font_size * 0.85, MIN_FONT_SIZE)
                                if selected_fontfile and os.path.exists(selected_fontfile) and not is_builtin:
                                    page.insert_textbox(
                                        expanded_rect,
                                        translated_text,
                                        fontsize=retry_font_size,
                                        fontname=selected_fontname,
                                        fontfile=selected_fontfile,
                                        color=color_tuple,
                                        align=fitz.TEXT_ALIGN_LEFT
                                    )
                                else:
                                    page.insert_textbox(
                                        expanded_rect,
                                        translated_text,
                                        fontsize=retry_font_size,
                                        fontname=selected_fontname,
                                        color=color_tuple,
                                        align=fitz.TEXT_ALIGN_LEFT
                                    )
                            
                            insert_success = True
                            if op_idx < 3:
                                print(f"    [第 {page_num + 1} 页, 文本块 {op_idx + 1}] ✅ textbox插入成功，字号: {adjusted_font_size:.1f}")
                        
                        except Exception as tb_e:
                            if op_idx < 3:
                                print(f"    [第 {page_num + 1} 页, 文本块 {op_idx + 1}] ⚠️ textbox失败: {tb_e}，尝试insert_text")
                        
                        # 如果textbox失败，使用insert_text作为备用
                        if not insert_success:
                            # 使用原始bbox的底部作为基线
                            y_pos = text_rect.y1 - adjusted_font_size * 0.15
                            point = fitz.Point(text_rect.x0, y_pos)
                            
                            if selected_fontfile and os.path.exists(selected_fontfile) and not is_builtin:
                                page.insert_text(
                                    point,
                                    translated_text,
                                    fontsize=adjusted_font_size,
                                    fontname=selected_fontname,
                                    fontfile=selected_fontfile,
                                    color=color_tuple
                                )
                            else:
                                page.insert_text(
                                    point,
                                    translated_text,
                                    fontsize=adjusted_font_size,
                                    fontname=selected_fontname,
                                    color=color_tuple
                                )
                            
                            if op_idx < 3:
                                print(f"    [第 {page_num + 1} 页, 文本块 {op_idx + 1}] ✅ insert_text备用成功")
                                
                    except Exception as e:
                        if op_idx < 3:
                            print(f"    [第 {page_num + 1} 页, 文本块 {op_idx + 1}] ❌ 插入失败: {e}")
                
                print(f"  [第 {page_num + 1} 页] 处理完成，共 {len(operations_sorted)} 个文本块")
        
        self._update_progress(90, '正在保存PDF文件...')
        # 使用压缩参数保存PDF
        doc.save(output_path, garbage=4, deflate=True, clean=False)
        doc.close()
        print(f"PDF文档翻译完成，已保存到: {output_path}")
        self._update_progress(95, '文件保存完成')
    
    def _escape_html(self, text):
        """转义HTML特殊字符，确保reportlab可以正确显示"""
        if not text:
            return ''
        # 转义HTML特殊字符
        text = text.replace('&', '&amp;')
        text = text.replace('<', '&lt;')
        text = text.replace('>', '&gt;')
        return text
    
    def _prepare_text_for_reportlab(self, text):
        """准备文本用于reportlab，保留格式并正确转义"""
        if not text:
            return ''
        
        # 先转义HTML特殊字符
        text = self._escape_html(text)
        
        # 将换行符转换为<br/>，保留段落结构
        lines = text.split('\n')
        result_lines = []
        for line in lines:
            if line.strip():
                result_lines.append(line.strip())
            else:
                result_lines.append('<br/>')
        
        # 合并连续的<br/>为一个
        result = '<br/>'.join(result_lines)
        # 清理连续的<br/>
        import re
        result = re.sub(r'(<br/>\s*){3,}', '<br/><br/>', result)
        
        return result
    
    def _create_pdf_with_reportlab(self, page_translation_map, pages_texts, total_pages, output_path):
        """使用 reportlab 重新生成 PDF，应用翻译结果"""
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak
        from reportlab.lib.enums import TA_LEFT
        
        doc = SimpleDocTemplate(output_path, pagesize=A4,
                                rightMargin=72, leftMargin=72,
                                topMargin=72, bottomMargin=72)
        
        styles = getSampleStyleSheet()
        # 创建支持中文的样式（使用默认字体，reportlab内置支持Unicode）
        chinese_style = ParagraphStyle(
            'ChineseStyle',
            parent=styles['Normal'],
            fontSize=10,
            leading=14,
            alignment=TA_LEFT,
            encoding='utf-8',
        )
        
        story = []
        
        # 为每一页生成内容
        for page_num in range(total_pages):
            if page_num > 0:
                story.append(PageBreak())
            
            # 获取翻译后的文本或原文
            if page_num in page_translation_map:
                text = page_translation_map[page_num]
            elif page_num < len(pages_texts) and pages_texts[page_num]:
                text = pages_texts[page_num]
            else:
                # 空页，添加一个空格以保持页面结构
                story.append(Paragraph('&nbsp;', chinese_style))
                story.append(PageBreak() if page_num < total_pages - 1 else Spacer(1, 0.1 * inch))
                continue
            
            if not text or not text.strip():
                continue
            
            # 准备文本（转义和格式化）
            try:
                text_prepared = self._prepare_text_for_reportlab(text)
                
                # 按段落分割文本（\n\n表示段落分隔）
                paragraphs = text.split('\n\n')
                for para in paragraphs:
                    if para.strip():
                        para_prepared = self._prepare_text_for_reportlab(para)
                        story.append(Paragraph(para_prepared, chinese_style))
                        story.append(Spacer(1, 0.15 * inch))
            except Exception as e:
                print(f"  警告: 第 {page_num + 1} 页文本处理出错: {e}")
                # 如果处理失败，尝试最简单的文本
                try:
                    text_simple = text.strip().replace('<', '&lt;').replace('>', '&gt;').replace('&', '&amp;')
                    story.append(Paragraph(text_simple, chinese_style))
                    story.append(Spacer(1, 0.15 * inch))
                except Exception as e2:
                    print(f"  错误: 无法处理第 {page_num + 1} 页文本: {e2}")
        
        # 生成 PDF
        doc.build(story)
        print(f"已使用 reportlab 重新生成 PDF，共 {total_pages} 页")
    
    def _is_english_or_number_only(self, text):
        """检查文本是否只包含英文、数字和常见标点符号"""
        if not text or not text.strip():
            return True
        
        # 移除非空格的空白字符（空格、换行、制表符等）
        text_clean = text.strip()
        if not text_clean:
            return True
        
        # 检查是否只包含英文、数字、空格和常见标点符号
        # 允许的字符：英文字母 a-z A-Z，数字 0-9，空格，以及常见标点符号
        import re
        # 匹配模式：只包含英文、数字、空格和常见标点符号（.,;:!?()-[]{}'"/）
        pattern = r'^[a-zA-Z0-9\s.,;:!?()\-\[\]{}\'"/]*$'
        return bool(re.match(pattern, text_clean))
    
    def translate_text(self, text, source_lang='auto', target_lang='zh'):
        """调用硅基流动API翻译文本"""
        if not text or not text.strip():
            return text
        
        # 如果文本只包含英文和数字，直接返回原文，不进行翻译
        if self._is_english_or_number_only(text):
            print(f"  跳过翻译（仅英文/数字）: {text[:50]}...")
            return text
        
        text_preview = text[:50] + "..." if len(text) > 50 else text
        print(f"  调用API翻译文本（{len(text)}字符）: {text_preview}")
        
        try:
            prompt = f"请将以下文本从{source_lang}翻译成{target_lang}。只返回翻译结果，不要添加任何解释或其他内容。\n\n原文：{text}"
            
            headers = {
                'Authorization': f'Bearer {self._get_api_key()}',
                'Content-Type': 'application/json'
            }
            
            data = {
                'model': self._get_model(),
                'messages': [
                    {
                        'role': 'user',
                        'content': prompt
                    }
                ],
                'temperature': 0.3,
                'max_tokens': 2000
            }
            
            print(f"  发送API请求...")
            # 单条翻译超时时间：120秒（单个文本块可能较长）
            response = requests.post(self._get_api_url(), headers=headers, json=data, timeout=120)
            print(f"  API响应状态码: {response.status_code}")
            response.raise_for_status()
            
            result = response.json()
            translated_text = result['choices'][0]['message']['content'].strip()
            print(f"  翻译完成: {translated_text[:50]}...")
            
            # 防止API限流
            time.sleep(0.5)
            
            return translated_text
        
        except requests.exceptions.Timeout:
            print(f"  ⚠️ API调用超时（文本: {text_preview}）")
            raise Exception(f"API翻译超时: 文本过长或网络问题")
        except Exception as e:
            print(f"  ❌ 翻译错误: {str(e)} (文本: {text_preview})")
            raise Exception(f"API翻译失败: {str(e)}")  # 抛出异常而不是静默失败
    
    def translate_texts_batch(self, texts, source_lang='auto', target_lang='zh', max_batch_chars=3000, max_batch_items=30):
        """文本聚合批量翻译：将多个文本块合并为 JSON 数组，一次性请求，按 ID 填回
        
        策略： [{"id":1,"text":"A"},{"id":2,"text":"B"}] -> 一次API -> [{"id":1,"text":"翻译A"},{"id":2,"text":"翻译B"}]
        收益：请求次数减少 90%+，整文档通常 2～5 次请求即可完成
        
        Args:
            texts: 文本列表
            source_lang: 源语言
            target_lang: 目标语言
            max_batch_chars: 每批最大字符数（避免单次请求过大导致超时）
            max_batch_items: 每批最大文本块数（块数过多时模型生成慢，易超时）
        
        Returns:
            翻译后的文本列表，顺序与输入一致
        """
        if not texts:
            return list(texts)  # 如果是空列表，返回空列表，但保持类型一致
        
        # 过滤空文本，保留 (原索引, 文本)，用于填回
        valid = [(i, t) for i, t in enumerate(texts) if t and str(t).strip()]
        if not valid:
            return list(texts)
        
        # 分离需要翻译的文本和只需保留原文的文本（仅英文/数字）
        translated_dict = {}  # orig_idx -> 翻译后的文本（先初始化为原文）
        items_to_translate = []  # 需要翻译的文本项
        id_to_orig_idx = {}  # 翻译批次id -> 原索引
        
        for orig_idx, text in valid:
            # 如果只包含英文和数字，直接保留原文，不翻译
            if self._is_english_or_number_only(str(text)):
                translated_dict[orig_idx] = str(text)
                print(f"    跳过翻译（仅英文/数字）: {str(text)[:50]}...")
            else:
                # 需要翻译的文本，加入批次（先清理XML转义字符）
                batch_id = len(items_to_translate)
                id_to_orig_idx[batch_id] = orig_idx
                cleaned_text = self._clean_xml_escapes(str(text))
                items_to_translate.append({"id": batch_id, "text": cleaned_text})
        
        # 如果没有需要翻译的文本，直接返回原文列表
        if not items_to_translate:
            result = list(texts)
            for orig_idx, text in valid:
                result[orig_idx] = str(text)
            return result
        
        # 为本批分配 id：0,1,2,...，用于 JSON 的 id 字段
        items = items_to_translate
        
        total = len(valid)
        total_to_translate = len(items_to_translate)
        total_skipped = total - total_to_translate
        total_chars = sum(len(item["text"]) for item in items)
        print(f"  文本聚合翻译: {total} 个文本块（跳过 {total_skipped} 个仅英文/数字，需翻译 {total_to_translate} 个）, 共 {total_chars} 字符")
        
        # 按字符数 + 块数分批，避免单批过大导致超时（222 块一次请求易 Read timed out）
        batches = []
        cur, cur_size = [], 0
        for it in items:
            n = len(it["text"])
            # 单块超长：单独成批
            if n > max_batch_chars:
                if cur:
                    batches.append(cur)
                    cur, cur_size = [], 0
                batches.append([it])
            # 本批已满：字符超限 或 块数超限
            elif (cur_size + n > max_batch_chars) or (len(cur) >= max_batch_items):
                batches.append(cur)
                cur, cur_size = [it], n
            else:
                cur.append(it)
                cur_size += n
        if cur:
            batches.append(cur)
        
        num_batches = len(batches)
        print(f"  分为 {num_batches} 批请求（每批 ≤{max_batch_chars} 字符 且 ≤{max_batch_items} 块）")
        print(f"  🚀 启用并发翻译，同时处理多个批次以加速翻译...")
        
        # translated_dict 已经在前面初始化，包含了仅英文/数字的原文，现在只添加翻译结果
        
        # 智能检测源语言：当 source_lang 为 'auto' 时，采样判断实际语言
        actual_source_lang = source_lang
        if source_lang == 'auto' and items_to_translate:
            sample_text = ''.join(it['text'] for it in items_to_translate[:10])
            if sample_text:
                kana_count = len(re.findall(r'[\u3040-\u309f\u30a0-\u30ff]', sample_text))
                if kana_count / len(sample_text) > 0.05:
                    actual_source_lang = '日文'
                    print(f"  语言检测: 检测到日文内容（假名比例 {kana_count/len(sample_text):.1%}），源语言设为'日文'")
                else:
                    actual_source_lang = '原文语言(自动检测)'
        
        # 使用并发执行多个批次，显著提升翻译速度
        # 根据批次数量动态调整并发数：最多8个并发，但不超过批次总数
        max_workers = min(8, num_batches)
        print(f"  并发配置: {max_workers} 个工作线程，同时处理 {max_workers} 个批次")
        
        # 使用线程安全的方式存储结果
        import threading
        result_lock = threading.Lock()
        completed_batches = 0
        
        def _translate_single_batch(batch_info):
            """翻译单个批次（用于并发执行）"""
            batch_idx, batch = batch_info
            batch_results = {}  # 返回 {orig_idx: translated_text}
            
            try:
                print(f"    [批次 {batch_idx + 1}/{num_batches}] 开始翻译，文本块数: {len(batch)}")
                
                # 构建 JSON 输入
                input_json = json.dumps(batch, ensure_ascii=False)
                
                prompt = f"""请将以下 JSON 数组中的每个 "text" 从 {actual_source_lang} 翻译成 {target_lang}。
要求：
1. 严格保持原 JSON 结构，只替换 "text" 的值；
2. "id" 必须原样保留；
3. 只输出一个 JSON 数组，不要任何解释、markdown 或多余符号；
4. 必须将所有外文内容完整翻译，不要保留任何原文字符。

输入 JSON：
{input_json}"""
                
                headers = {
                    'Authorization': f'Bearer {self._get_api_key()}',
                    'Content-Type': 'application/json'
                }
                data = {
                    'model': self._get_model(),
                    'messages': [{'role': 'user', 'content': prompt}],
                    'temperature': 0.3,
                    'max_tokens': 8000,
                }
                
                # 单批块数、字符数已限制，适当延长超时以应对网络波动和长文本处理
                # 增加超时时间：每批最多3000字符，预计需要3-5分钟处理时间
                response = requests.post(self._get_api_url(), headers=headers, json=data, timeout=300)
                response.raise_for_status()
                raw = response.json()['choices'][0]['message']['content'].strip()
                
                # 尝试从返回中提取 JSON 数组（兼容被 markdown 包裹等情况）
                parsed = self._parse_batch_json_response(raw, len(batch))
                
                if parsed is not None:
                    for obj in parsed:
                        bid = obj.get('id')
                        try:
                            bid = int(bid) if bid is not None else None
                        except (TypeError, ValueError):
                            bid = None
                        tt = obj.get('text') or obj.get('translated') or ''
                        if isinstance(tt, str):
                            tt = tt.strip()
                        if bid is not None and bid in id_to_orig_idx:
                            batch_results[id_to_orig_idx[bid]] = tt
                    # 本批解析成功，检查是否有漏
                    for it in batch:
                        oi = id_to_orig_idx.get(it['id'])
                        if oi is not None and oi not in batch_results:
                            batch_results[oi] = it['text']  # 漏掉的保留原文
                else:
                    # JSON 解析失败，回退到分隔符方案
                    print(f"      [批次 {batch_idx + 1}] ⚠️ JSON 解析失败，回退到分隔符方案")
                    self._batch_fallback_separator(batch, id_to_orig_idx, batch_results, source_lang, target_lang)
                
                print(f"    [批次 {batch_idx + 1}/{num_batches}] ✅ 翻译完成，处理了 {len(batch_results)} 个文本块")
                return batch_idx, batch_results, None
                
            except Exception as e:
                print(f"      [批次 {batch_idx + 1}] ❌ 批次请求失败: {e}，回退到逐条翻译")
                # 回退到逐条翻译
                for it in batch:
                    oi = id_to_orig_idx.get(it['id'])
                    if oi is None:
                        continue
                    try:
                        batch_results[oi] = self.translate_text(it['text'], source_lang, target_lang)
                    except Exception as e2:
                        batch_results[oi] = it['text']
                return batch_idx, batch_results, str(e)
        
        # 并发执行所有批次
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # 提交所有批次任务
            future_to_batch = {executor.submit(_translate_single_batch, (idx, batch)): idx 
                              for idx, batch in enumerate(batches)}
            
            # 收集结果（按完成顺序，但不按批次顺序）
            for future in as_completed(future_to_batch):
                batch_idx, batch_results, error = future.result()
                # 合并结果到主字典（线程安全）
                with result_lock:
                    translated_dict.update(batch_results)
                    completed_batches += 1
                    # 更新进度
                    progress = 40 + int((completed_batches / num_batches) * 30)
                    self._update_progress(progress, f'已完成 {completed_batches}/{num_batches} 个批次...')
                    print(f"  进度: {completed_batches}/{num_batches} 批次完成")
                    if error:
                        print(f"  ⚠️ 批次 {batch_idx + 1} 有错误: {error}")
        
        # 验证所有需要翻译的文本都已处理
        missing_count = 0
        for it in items_to_translate:
            orig_idx = id_to_orig_idx.get(it['id'])
            if orig_idx is not None and orig_idx not in translated_dict:
                missing_count += 1
                print(f"  ⚠️ 索引 {orig_idx} 未翻译，保留原文")
                translated_dict[orig_idx] = it['text']
        
        if missing_count > 0:
            print(f"  ⚠️ 共有 {missing_count} 个文本块未被翻译，已保留原文")
        
        # 按原始顺序填回
        result = list(texts)  # 先复制原始列表，保持长度一致
        
        # 确保所有 valid 中的索引都有对应的翻译结果
        for orig_idx, text in valid:
            if orig_idx not in translated_dict:
                # 如果某个索引没有被处理，保留原文
                print(f"警告: 索引 {orig_idx} 的文本未被翻译，保留原文: {str(text)[:50]}...")
                translated_dict[orig_idx] = str(text)
        
        # 将翻译结果填入 result（同时清理可能残留的XML转义字符）
        for idx, t in translated_dict.items():
            if 0 <= idx < len(result):  # 确保索引在有效范围内
                result[idx] = self._clean_xml_escapes(str(t)) if t else t
        
        # 确保返回的列表长度与输入完全一致
        if len(result) != len(texts):
            print(f"警告: 结果列表长度 ({len(result)}) 与输入长度 ({len(texts)}) 不匹配，进行调整")
            if len(result) < len(texts):
                # 如果结果太短，补充原始值（空文本）
                result.extend([texts[i] for i in range(len(result), len(texts))])
            else:
                # 如果结果太长，截断到输入长度
                result = result[:len(texts)]
        
        # 最终验证：确保长度完全一致
        if len(result) != len(texts):
            print(f"严重错误: 结果长度 ({len(result)}) 与输入长度 ({len(texts)}) 不一致，强制调整")
            # 强制调整到正确长度
            if len(result) < len(texts):
                result.extend([texts[i] if i < len(texts) else '' for i in range(len(result), len(texts))])
            else:
                result = result[:len(texts)]
        
        # 最终安全检查：确保返回的列表长度绝对正确
        if len(result) != len(texts):
            print(f"❌ 致命错误: 无法修复长度不匹配问题 (result: {len(result)}, texts: {len(texts)})")
            # 最后的保险：重建列表
            result = [texts[i] if i < len(texts) else '' for i in range(len(texts))]
        
        print(f"translate_texts_batch 返回: 输入长度={len(texts)}, 输出长度={len(result)}")
        return result
    
    def _parse_batch_json_response(self, raw: str, expected_len: int):
        """从模型返回中解析 JSON 数组，兼容 ```json ... ``` 或纯数组，支持 DeepSeek-R1 模型"""
        if not raw:
            return None
        
        # 去掉 DeepSeek-R1 模型的 <think>...</think> 推理标签
        clean_raw = re.sub(r'<think>[\s\S]*?</think>', '', raw, flags=re.IGNORECASE)
        
        # 去掉可能的 markdown 代码块
        m = re.search(r'\[[\s\S]*\]', clean_raw)
        if not m:
            # 如果清理后找不到，尝试在原始输出中查找
            m = re.search(r'\[[\s\S]*\]', raw)
            if not m:
                print(f"      ⚠️ JSON 解析：未找到数组结构")
                return None
        try:
            arr = json.loads(m.group(0))
            if isinstance(arr, list) and len(arr) >= 0:
                return arr
        except json.JSONDecodeError as e:
            print(f"      ⚠️ JSON 解析错误: {e}")
            pass
        return None
    
    def _batch_fallback_separator(self, batch, id_to_orig_idx, translated_dict, source_lang, target_lang):
        """JSON 不可用时，用分隔符合并请求，再按顺序拆开填回"""
        sep = "\n\n---SEP---\n\n"
        texts = [x['text'] for x in batch]
        combined = sep.join(texts)
        prompt = f"请将以下文本从{source_lang}翻译成{target_lang}。按块用分隔符分隔，只返回翻译结果，不要任何解释。\n\n原文：\n{combined}"
        try:
            r = requests.post(
                self._get_api_url(),
                headers={'Authorization': f'Bearer {self._get_api_key()}', 'Content-Type': 'application/json'},
                json={'model': self._get_model(), 'messages': [{'role': 'user', 'content': prompt}], 'temperature': 0.3, 'max_tokens': 8000},
                timeout=300
            )
            r.raise_for_status()
            out = r.json()['choices'][0]['message']['content'].strip()
            
            # 去掉 DeepSeek-R1 模型的 <think>...</think> 推理标签
            out = re.sub(r'<think>[\s\S]*?</think>', '', out, flags=re.IGNORECASE).strip()
            
            parts = [p.strip() for p in out.split(sep)]
            print(f"        分隔符方案: 输入 {len(batch)} 块, 输出 {len(parts)} 块")
            for i, it in enumerate(batch):
                oi = id_to_orig_idx.get(it['id'])
                if oi is not None:
                    translated_dict[oi] = parts[i] if i < len(parts) else it['text']
        except Exception as e:
            print(f"        分隔符方案失败: {e}")
            for it in batch:
                oi = id_to_orig_idx.get(it['id'])
                if oi is not None:
                    try:
                        translated_dict[oi] = self.translate_text(it['text'], source_lang, target_lang)
                    except Exception:
                        translated_dict[oi] = it['text']
    
    def translate_docx(self, filepath, source_lang, target_lang, output_path):
        """翻译Word文档，保持格式和图片，使用批量翻译优化速度"""
        self._update_progress(20, '正在分析Word文档...')
        doc = Document(filepath)
        
        def has_image(run):
            """检查 run 是否包含图片"""
            # 检查是否有 drawing 元素（图片）
            drawings = run._element.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}drawing')
            if drawings:
                return True
            # 检查是否有 pict 元素（旧版图片格式）
            picts = run._element.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pict')
            if picts:
                return True
            # 检查 drawingML 命名空间
            drawings_ml = run._element.findall('.//{http://schemas.openxmlformats.org/drawingml/2006/main}blip')
            if drawings_ml:
                return True
            return False
        
        def collect_paragraph_text_runs(paragraph):
            """收集段落中需要翻译的文本 runs（排除图片）"""
            text_runs = []
            full_text_parts = []
            for run_idx, run in enumerate(paragraph.runs):
                if has_image(run):
                    # 图片 run，跳过但记录位置
                    continue
                if run.text.strip():
                    text_runs.append((run_idx, run))
                    full_text_parts.append(run.text)
            # 返回所有文本 run 和合并后的完整文本
            return text_runs, ''.join(full_text_parts)
        
        # 收集所有需要翻译的文本块
        text_items = []
        
        # 收集段落文本（保留图片信息）
        for para_idx, paragraph in enumerate(doc.paragraphs):
            text_runs, full_text = collect_paragraph_text_runs(paragraph)
            if full_text.strip():
                text_items.append(('paragraph', para_idx, paragraph, text_runs, full_text))
        
        # 收集表格文本（包括嵌套表格）
        def collect_table_texts(table, table_idx, parent_path=""):
            """递归收集表格文本，支持嵌套表格"""
            for row_idx, row in enumerate(table.rows):
                for cell_idx, cell in enumerate(row.cells):
                    cell_path = f"{parent_path}_{table_idx}_{row_idx}_{cell_idx}" if parent_path else f"{table_idx}_{row_idx}_{cell_idx}"
                    # 收集单元格中每个段落的文本
                    cell_text_parts = []
                    cell_paragraphs_info = []
                    for para_idx, para in enumerate(cell.paragraphs):
                        text_runs, para_text = collect_paragraph_text_runs(para)
                        if para_text.strip():
                            cell_paragraphs_info.append((para_idx, para, text_runs, para_text))
                            cell_text_parts.append(para_text)
                    if cell_text_parts:
                        # 合并所有段落文本，用换行分隔
                        full_cell_text = '\n'.join(cell_text_parts)
                        text_items.append(('table_cell', cell_path, cell, cell_paragraphs_info, full_cell_text))
                    # 检查单元格内的嵌套表格
                    if cell.tables:
                        for nested_idx, nested_table in enumerate(cell.tables):
                            collect_table_texts(nested_table, nested_idx, cell_path)
        
        for table_idx, table in enumerate(doc.tables):
            collect_table_texts(table, table_idx)
        
        # 收集页眉和页脚文本
        for section_idx, section in enumerate(doc.sections):
            # 处理页眉
            if section.header:
                for para_idx, paragraph in enumerate(section.header.paragraphs):
                    text_runs, full_text = collect_paragraph_text_runs(paragraph)
                    if full_text.strip():
                        text_items.append(('header_paragraph', (section_idx, para_idx), paragraph, text_runs, full_text))
                # 处理页眉中的表格
                for table_idx, table in enumerate(section.header.tables):
                    collect_table_texts(table, table_idx, f"header_{section_idx}")
            
            # 处理页脚
            if section.footer:
                for para_idx, paragraph in enumerate(section.footer.paragraphs):
                    text_runs, full_text = collect_paragraph_text_runs(paragraph)
                    if full_text.strip():
                        text_items.append(('footer_paragraph', (section_idx, para_idx), paragraph, text_runs, full_text))
                # 处理页脚中的表格
                for table_idx, table in enumerate(section.footer.tables):
                    collect_table_texts(table, table_idx, f"footer_{section_idx}")
        
        print(f"Word文档共收集到 {len(text_items)} 个文本块需要翻译")
        self._update_progress(40, f'收集到 {len(text_items)} 个文本块，开始批量翻译...')
        
        # 批量翻译
        translated_texts = []
        if text_items:
            texts_to_translate = [item[4] for item in text_items]  # 第5个元素是完整文本
            translated_texts = self.translate_texts_batch(texts_to_translate, source_lang, target_lang)
            self._update_progress(70, '翻译完成，正在应用格式...')
        
        def apply_translation_to_runs(text_runs, translated_text, original_text):
            """将翻译结果应用到 runs，保持格式"""
            if not text_runs:
                return
            
            # 如果只有一个 run，直接替换
            if len(text_runs) == 1:
                run_idx, run = text_runs[0]
                run.text = translated_text
                return
            
            # 多个 runs：将翻译文本放在第一个 run，清空其他 runs
            # 这样可以保持第一个 run 的格式
            first_run_idx, first_run = text_runs[0]
            first_run.text = translated_text
            
            # 清空其他 runs（但保留它们以维持文档结构）
            for run_idx, run in text_runs[1:]:
                run.text = ''
        
        # 应用翻译结果
        for item_idx, item in enumerate(text_items):
            item_type = item[0]
            translated_text = translated_texts[item_idx] if item_idx < len(translated_texts) else item[4]
            
            if item_type == 'paragraph':
                para_idx, paragraph, text_runs, original_text = item[1], item[2], item[3], item[4]
                apply_translation_to_runs(text_runs, translated_text, original_text)
                
            elif item_type == 'table_cell':
                cell_path, cell, cell_paragraphs_info, original_text = item[1], item[2], item[3], item[4]
                # 翻译文本按换行拆分，对应每个段落
                translated_parts = translated_text.split('\n')
                for i, (para_idx, para, text_runs, para_original) in enumerate(cell_paragraphs_info):
                    if i < len(translated_parts):
                        apply_translation_to_runs(text_runs, translated_parts[i], para_original)
                    else:
                        # 如果翻译部分不够，使用最后一部分或保留原文
                        apply_translation_to_runs(text_runs, translated_parts[-1] if translated_parts else para_original, para_original)
                        
            elif item_type in ('header_paragraph', 'footer_paragraph'):
                _, paragraph, text_runs, original_text = item[1], item[2], item[3], item[4]
                apply_translation_to_runs(text_runs, translated_text, original_text)
        
        self._update_progress(90, '正在保存文件...')
        doc.save(output_path)
        print(f"Word文档翻译完成，已保存到: {output_path}")
        self._update_progress(95, '文件保存完成')
    
    def _clean_xml_escapes(self, text):
        """清理 Office Open XML 中的转义字符序列
        
        Office XML 使用 _xHHHH_ 格式来转义控制字符，如：
        - _x000B_ = 垂直制表符 (Vertical Tab)
        - _x000D_ = 回车符 (Carriage Return)
        - _x000A_ = 换行符 (Line Feed)
        - _x001F_ = 单元分隔符
        等等
        
        这些在翻译后可能显示为乱码，需要清理
        """
        import re
        if not text:
            return text
        # 匹配 _xHHHH_ 格式的转义序列（H为十六进制数字）
        # 将控制字符（0x00-0x1F）替换为空格或删除
        def replace_escape(match):
            hex_code = match.group(1)
            char_code = int(hex_code, 16)
            # 控制字符（0x00-0x1F）替换处理
            if char_code == 0x0A:  # 换行符保留为换行
                return '\n'
            elif char_code == 0x0D:  # 回车符忽略
                return ''
            elif char_code == 0x09:  # 制表符保留
                return '\t'
            elif char_code < 0x20:  # 其他控制字符（包括0x0B垂直制表符）替换为空格
                return ' '
            else:
                # 非控制字符尝试转换为实际字符
                try:
                    return chr(char_code)
                except:
                    return ''
        
        cleaned = re.sub(r'_[xX]([0-9A-Fa-f]{4})_', replace_escape, text)
        # 清理多余的空格
        cleaned = re.sub(r'  +', ' ', cleaned)
        return cleaned
    
    def _save_paragraph_format(self, paragraph):
        """保存段落的格式信息"""
        format_info = {
            'alignment': paragraph.alignment,
            'level': paragraph.level,
            'space_after': paragraph.space_after,
            'space_before': paragraph.space_before,
            'line_spacing': paragraph.line_spacing,
            'runs': []
        }
        
        # 保存每个run的格式
        for run in paragraph.runs:
            run_format = {
                'text': run.text,
                'font_name': run.font.name if run.font.name else None,
                'font_size': run.font.size if run.font.size else None,
                'font_bold': run.font.bold if run.font.bold is not None else None,
                'font_italic': run.font.italic if run.font.italic is not None else None,
                'font_underline': run.font.underline if run.font.underline is not None else None,
            }
            
            # 保存字体颜色 - 改进：尝试多种方式获取颜色
            try:
                if run.font.color:
                    color_type = run.font.color.type
                    if color_type == 1:  # RGB color
                        run_format['font_color_rgb'] = run.font.color.rgb
                        run_format['font_color_type'] = 1
                    elif color_type == 2:  # Theme color
                        run_format['font_color_theme'] = run.font.color.theme_color
                        run_format['font_color_type'] = 2
                        # 保存亮度调整
                        try:
                            run_format['font_color_brightness'] = run.font.color.brightness
                        except Exception:
                            run_format['font_color_brightness'] = None
                    else:
                        # 尝试直接获取 RGB 值（即使 type 为 None）
                        try:
                            rgb = run.font.color.rgb
                            if rgb:
                                run_format['font_color_rgb'] = rgb
                                run_format['font_color_type'] = 1
                        except Exception:
                            pass
            except Exception as e:
                # 颜色获取失败，忽略
                pass
            
            format_info['runs'].append(run_format)
        
        return format_info
    
    def _restore_paragraph_format(self, paragraph, format_info, translated_text, original_text=None, shape_width=None, shape_height=None):
        """恢复段落格式并设置翻译后的文本，智能调整字体大小防止溢出
        
        关键改进：尽量保留原始 run 的格式，避免破坏继承的颜色
        """
        # 清理翻译文本中的XML转义字符
        translated_text = self._clean_xml_escapes(translated_text)
        
        # 策略改进：如果段落有现有的 runs，尝试保留第一个 run 并修改其文本
        # 这样可以保持从形状/母版继承的颜色
        existing_runs = list(paragraph.runs)
        
        if existing_runs and len(existing_runs) > 0:
            # 保留第一个 run，修改其文本，删除其他 runs
            first_run = existing_runs[0]
            
            # 保存第一个 run 的格式信息（用于后续调整字体大小）
            original_font_size = first_run.font.size
            
            # 设置翻译后的文本到第一个 run
            first_run.text = translated_text
            
            # 删除其他 runs（保留段落结构）
            for run in existing_runs[1:]:
                run.text = ''
            
            # 智能调整字体大小：如果翻译后文本明显更长，自动缩小字体
            if original_font_size and original_text:
                adjusted_font_size = self._calculate_adjusted_font_size(
                    original_text, 
                    translated_text, 
                    original_font_size,
                    shape_width,
                    shape_height
                )
                first_run.font.size = adjusted_font_size
        else:
            # 没有现有 runs，需要创建新的（使用原来的逻辑）
            self._restore_paragraph_format_legacy(paragraph, format_info, translated_text, original_text, shape_width, shape_height)
        
        # 恢复段落级别格式
        if format_info['alignment'] is not None:
            paragraph.alignment = format_info['alignment']  # type: ignore
        if format_info['level'] is not None:
            paragraph.level = format_info['level']
        if format_info['space_after'] is not None:
            paragraph.space_after = format_info['space_after']
        if format_info['space_before'] is not None:
            paragraph.space_before = format_info['space_before']
        if format_info['line_spacing'] is not None:
            paragraph.line_spacing = format_info['line_spacing']
    
    def _restore_paragraph_format_legacy(self, paragraph, format_info, translated_text, original_text=None, shape_width=None, shape_height=None):
        """传统方式恢复段落格式（当没有现有 runs 时使用）"""
        # 清除原有内容
        paragraph.clear()
        
        # 设置翻译后的文本
        if format_info['runs']:
            # 如果有多个run，尝试按比例分配文本，或使用第一个run的格式
            # 简化处理：使用第一个run的格式
            first_run_format = format_info['runs'][0]
            run = paragraph.add_run()
            run.text = translated_text
            
            # 关键修复：清除run的背景色/高亮，防止出现底色
            try:
                from lxml import etree
                # 查找并移除highlight元素
                for highlight in run.font._element.findall('.//{http://schemas.openxmlformats.org/drawingml/2006/main}highlight'):
                    highlight.getparent().remove(highlight)
                # 查找并移除solidFill等填充元素（如果存在于错误位置）
                for elem in run._r.findall('.//{http://schemas.openxmlformats.org/drawingml/2006/main}solidFill'):
                    parent = elem.getparent()
                    # 只移除rPr下的solidFill（文字背景），保留其他位置的
                    if parent is not None and parent.tag.endswith('rPr'):
                        parent.remove(elem)
            except Exception:
                pass  # 忽略清除背景色的错误
            
            # 恢复字体格式
            font = run.font
            if first_run_format['font_name']:
                font.name = first_run_format['font_name']
            
            # 智能调整字体大小：如果翻译后文本明显更长，自动缩小字体
            if first_run_format['font_size']:
                original_font_size = first_run_format['font_size']
                adjusted_font_size = self._calculate_adjusted_font_size(
                    original_text, 
                    translated_text, 
                    original_font_size,
                    shape_width,
                    shape_height
                )
                font.size = adjusted_font_size
            
            if first_run_format['font_bold'] is not None:
                font.bold = first_run_format['font_bold']
            if first_run_format['font_italic'] is not None:
                font.italic = first_run_format['font_italic']
            if first_run_format['font_underline'] is not None:
                font.underline = first_run_format['font_underline']
            
            # 恢复字体颜色 - 关键修复：确保颜色始终被设置
            color_restored = False
            if 'font_color_type' in first_run_format and first_run_format['font_color_type']:
                from pptx.dml.color import RGBColor
                if first_run_format['font_color_type'] == 1 and 'font_color_rgb' in first_run_format and first_run_format['font_color_rgb']:
                    font.color.rgb = first_run_format['font_color_rgb']
                    color_restored = True
                elif first_run_format['font_color_type'] == 2 and 'font_color_theme' in first_run_format and first_run_format['font_color_theme'] is not None:
                    font.color.theme_color = first_run_format['font_color_theme']
                    # 如果有亮度调整，也恢复
                    if 'font_color_brightness' in first_run_format and first_run_format['font_color_brightness'] is not None:
                        font.color.brightness = first_run_format['font_color_brightness']
                    color_restored = True
            
            # 如果颜色没有被恢复，且原始格式中有直接保存的 RGB 值，使用它
            if not color_restored and 'font_color_rgb' in first_run_format and first_run_format['font_color_rgb']:
                from pptx.dml.color import RGBColor
                font.color.rgb = first_run_format['font_color_rgb']
                color_restored = True
            
            # 最后的保险：如果仍然没有颜色，设置为黑色（避免白底白字）
            if not color_restored:
                from pptx.dml.color import RGBColor
                # 检查是否是深色背景（通过检查主题颜色类型）
                # 默认使用黑色，这在大多数情况下是安全的
                font.color.rgb = RGBColor(0, 0, 0)
        else:
            # 如果没有run格式信息，直接设置文本
            paragraph.text = translated_text
    
    def _calculate_adjusted_font_size(self, original_text, translated_text, original_font_size, shape_width=None, shape_height=None):
        """智能计算调整后的字体大小，防止文本溢出
        
        Args:
            original_text: 原始文本
            translated_text: 翻译后的文本
            original_font_size: 原始字体大小（Pt单位）
            shape_width: 文本框宽度（可选）
            shape_height: 文本框高度（可选）
        
        Returns:
            调整后的字体大小（Pt对象）
        """
        from pptx.util import Pt
        
        # 如果没有原始文本或字体大小，直接返回原始值
        if not original_text or not translated_text or not original_font_size:
            return original_font_size
        
        # 提取字体大小的点数值
        original_size_pt = original_font_size.pt if hasattr(original_font_size, 'pt') else float(original_font_size)
        
        # 计算文本长度比例（字符数）
        original_len = len(original_text.strip())
        translated_len = len(translated_text.strip())
        
        # 如果翻译后文本没有变长或变短，保持原大小
        if translated_len <= original_len:
            return original_font_size
        
        # 计算长度增长比例
        length_ratio = translated_len / original_len
        
        # 根据长度比例确定缩放策略
        if length_ratio <= 1.2:
            # 长度增加≤20%，不调整
            scale_factor = 1.0
        elif length_ratio <= 1.5:
            # 长度增加20%-50%，轻微缩小（90%）
            scale_factor = 0.9
        elif length_ratio <= 2.0:
            # 长度增加50%-100%，中度缩小（80%）
            scale_factor = 0.8
        elif length_ratio <= 2.5:
            # 长度增加100%-150%，较大缩小（70%）
            scale_factor = 0.7
        else:
            # 长度增加>150%，大幅缩小（60%）
            scale_factor = 0.6
        
        # 计算调整后的字体大小
        adjusted_size_pt = original_size_pt * scale_factor
        
        # 设置最小字体大小限制（避免过小）
        min_size_pt = 8.0  # 最小8磅
        if adjusted_size_pt < min_size_pt:
            adjusted_size_pt = min_size_pt
        
        # 如果原始字体已经很小（<12磅），限制最大缩小比例
        if original_size_pt < 12.0 and scale_factor < 0.85:
            adjusted_size_pt = original_size_pt * 0.85
        
        return Pt(adjusted_size_pt)
    
    def _get_shape_by_index(self, slide, shape_idx):
        """根据索引获取形状，支持嵌套组合框
        
        shape_idx 可以是:
        - int: 顶层形状 slide.shapes[idx]
        - (parent_idx, sub_idx): 组合框中的形状，parent_idx 可能是 int 或嵌套元组
        """
        if isinstance(shape_idx, int):
            return slide.shapes[shape_idx]
        # 嵌套元组: (parent_idx, sub_idx)
        parent_idx, sub_idx = shape_idx
        parent_shape = self._get_shape_by_index(slide, parent_idx)  # 递归解析 parent
        if hasattr(parent_shape, "shapes"):  # pyright: ignore
            return parent_shape.shapes[sub_idx]  # pyright: ignore
        raise ValueError(f"形状 {parent_idx} 不是组合框，无法获取子形状 {sub_idx}")
    
    def _collect_shape_texts(self, shape, slide_num, shape_idx, text_items, is_in_group=False):
        """递归收集形状中的文本（包括组合框中的子形状）
        
        Args:
            shape: 要处理的形状
            slide_num: 幻灯片索引
            shape_idx: 形状索引
            text_items: 文本项列表（会被修改）
            is_in_group: 是否在组合框中
        """
        # 保存文本框的位置和大小（确保不变）
        shape_left = shape.left
        shape_top = shape.top
        shape_width = shape.width
        shape_height = shape.height
        
        # 检查是否是组合框（Group）
        if hasattr(shape, "shapes") and len(shape.shapes) > 0:  # pyright: ignore
            # 这是一个组合框，递归处理其中的子形状
            print(f"    发现组合框，包含 {len(shape.shapes)} 个子形状")
            for sub_shape_idx, sub_shape in enumerate(shape.shapes):  # pyright: ignore
                # 递归处理子形状，使用特殊的索引标识
                self._collect_shape_texts(
                    sub_shape, 
                    slide_num, 
                    (shape_idx, sub_shape_idx),  # 使用元组标识组合框中的形状
                    text_items, 
                    is_in_group=True
                )
        
        # 处理文本框和文本框框架
        text_collected = False  # 标记是否收集到文本
        
        if hasattr(shape, "text_frame"):  # pyright: ignore
            text_frame = shape.text_frame
            
            if text_frame:  # 确保text_frame不为None
                for para_idx, paragraph in enumerate(text_frame.paragraphs):
                    original_text = self._clean_xml_escapes(paragraph.text)  # 清理XML转义字符
                    if original_text.strip():
                        format_info = self._save_paragraph_format(paragraph)
                        text_items.append(('text_frame', slide_num, shape_idx, para_idx, paragraph, format_info, original_text, shape_left, shape_top, shape_width, shape_height, is_in_group))
                        text_collected = True
        
        # 关键修复：如果text_frame中没有收集到文本，检查shape.text
        # 这对于箭头形状和某些特殊形状很重要
        if not text_collected and hasattr(shape, "text"):
            shape_text = self._clean_xml_escapes(getattr(shape, "text", ""))  # 清理XML转义字符
            if shape_text and shape_text.strip():
                if hasattr(shape, "text_frame"):  # pyright: ignore
                    text_frame = getattr(shape, "text_frame", None)  # pyright: ignore
                    if text_frame and text_frame.paragraphs:
                        para = text_frame.paragraphs[0]
                        format_info = self._save_paragraph_format(para)
                        text_items.append(('text_frame_simple', slide_num, shape_idx, 0, para, format_info, shape_text, shape_left, shape_top, shape_width, shape_height, is_in_group))
                    else:
                        text_items.append(('text_direct', slide_num, shape_idx, None, shape, None, shape_text, shape_left, shape_top, shape_width, shape_height, is_in_group))
                else:
                    text_items.append(('text_direct', slide_num, shape_idx, None, shape, None, shape_text, shape_left, shape_top, shape_width, shape_height, is_in_group))
        
        # 处理表格 - 增强：确保表格中每个单元格的每个段落都被处理
        if hasattr(shape, "has_table") and getattr(shape, "has_table", False):  # pyright: ignore
            table = getattr(shape, "table")  # pyright: ignore
            print(f"    发现表格，{len(table.rows)} 行 x {len(table.columns)} 列")
            
            for row_idx, row in enumerate(table.rows):
                for cell_idx, cell in enumerate(row.cells):
                    # 优先处理text_frame中的所有段落
                    if cell.text_frame:
                        for para_idx, paragraph in enumerate(cell.text_frame.paragraphs):
                            para_text = self._clean_xml_escapes(paragraph.text)  # 清理XML转义字符
                            if para_text and para_text.strip():
                                format_info = self._save_paragraph_format(paragraph)
                                text_items.append(('table_cell', slide_num, shape_idx, (row_idx, cell_idx, para_idx), paragraph, format_info, para_text, None, None, None, None, is_in_group))
                    # 备用：如果text_frame没有内容，检查cell.text
                    elif hasattr(cell, "text") and cell.text and cell.text.strip():
                        cell_text = self._clean_xml_escapes(cell.text)  # 清理XML转义字符
                        text_items.append(('table_cell_direct', slide_num, shape_idx, (row_idx, cell_idx), cell, None, cell_text, None, None, None, None, is_in_group))
        
        # 新增：处理占位符（Placeholder）中的文本
        if hasattr(shape, "is_placeholder") and shape.is_placeholder:
            # 占位符的文本已经在上面的text_frame处理中收集了
            # 这里只是确保不遗漏
            pass
        
        # 新增：处理SmartArt图形（通过遍历其内部元素）
        # SmartArt在python-pptx中通常表现为组合框，上面已处理
        # 但有些SmartArt可能有特殊结构，这里额外检查
        try:
            if hasattr(shape, "_element"):
                # 查找所有a:t元素（DrawingML文本元素）
                from lxml import etree
                nsmap = {
                    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
                    'p': 'http://schemas.openxmlformats.org/presentationml/2006/main'
                }
                # 如果形状有未被收集的文本，尝试直接访问XML
                if not text_collected and not (hasattr(shape, "has_table") and shape.has_table):
                    t_elements = shape._element.findall('.//a:t', nsmap)
                    for t_elem in t_elements:
                        if t_elem.text and t_elem.text.strip():
                            # 检查这个文本是否已经被收集
                            already_collected = False
                            for item in text_items:
                                if item[6] == t_elem.text:
                                    already_collected = True
                                    break
                            if not already_collected:
                                # 尝试找到包含此文本的paragraph
                                if hasattr(shape, "text_frame") and shape.text_frame:
                                    for para_idx, para in enumerate(shape.text_frame.paragraphs):
                                        if t_elem.text in para.text:
                                            format_info = self._save_paragraph_format(para)
                                            text_items.append(('text_frame', slide_num, shape_idx, para_idx, para, format_info, para.text, shape_left, shape_top, shape_width, shape_height, is_in_group))
                                            break
        except Exception as e:
            # 忽略XML解析错误
            pass
    
    def translate_pptx(self, filepath, source_lang, target_lang, output_path):
        """翻译PPTX文档，完整保持格式（字体、颜色、大小、位置），使用批量翻译优化速度，支持组合框"""
        prs = Presentation(filepath)
        total_slides = len(prs.slides)
        print(f"开始翻译PPTX，共 {total_slides} 页")
        self._update_progress(20, f'分析PPTX文档，共 {total_slides} 页')
        
        # 第一遍：收集所有需要翻译的文本块及其格式信息（包括组合框中的文本）
        text_items = []  # [(type, slide_idx, shape_idx, para_idx, paragraph, format_info, original_text, left, top, width, height, is_in_group), ...]
        
        for slide_num, slide in enumerate(prs.slides):
            print(f"收集第 {slide_num + 1}/{total_slides} 页的文本...")
            
            for shape_idx, shape in enumerate(slide.shapes):
                # 使用辅助函数递归收集文本（包括组合框）
                self._collect_shape_texts(shape, slide_num, shape_idx, text_items, is_in_group=False)
        
        print(f"共收集到 {len(text_items)} 个文本块需要翻译")
        self._update_progress(40, f'收集到 {len(text_items)} 个文本块，开始批量翻译...')
        
        # 批量翻译所有文本
        if text_items:
            texts_to_translate = [item[6] for item in text_items]  # 提取原始文本
            translated_texts = self.translate_texts_batch(texts_to_translate, source_lang, target_lang)
            print(f"批量翻译完成，开始应用翻译结果...")
            self._update_progress(70, '翻译完成，正在应用格式...')
        
        # 第二遍：应用翻译结果并恢复格式
        for item_idx, item in enumerate(text_items):
            item_type = item[0]
            slide_num = item[1]
            shape_idx = item[2]
            para_idx = item[3]
            target_obj = item[4]
            format_info = item[5]
            original_text = item[6]  # 原始文本
            translated_text = translated_texts[item_idx] if item_idx < len(translated_texts) else item[6]
            shape_left, shape_top, shape_width, shape_height = item[7], item[8], item[9], item[10]
            is_in_group = item[11] if len(item) > 11 else False
            
            slide = prs.slides[slide_num]
            
            # 根据索引获取形状（支持嵌套组合框）
            try:
                shape = self._get_shape_by_index(slide, shape_idx)
            except (ValueError, IndexError, KeyError) as e:
                print(f"警告: 无法获取形状 {shape_idx}，跳过: {e}")
                continue
            
            if item_type == 'text_frame':
                # 关键修复：对于组合框中的文本，需要从重新获取的形状中获取段落对象
                # 因为之前保存的 paragraph 对象引用可能已失效
                if is_in_group:
                    # 从重新获取的形状中获取对应的段落
                    if hasattr(shape, "text_frame") and shape.text_frame:  # pyright: ignore
                        text_frame = shape.text_frame
                        if para_idx < len(text_frame.paragraphs):
                            target_paragraph = text_frame.paragraphs[para_idx]
                            self._restore_paragraph_format(target_paragraph, format_info, translated_text, original_text, shape_width, shape_height)
                        else:
                            print(f"警告: 组合框中的形状段落索引 {para_idx} 超出范围，跳过")
                            continue
                    else:
                        print(f"警告: 组合框中的形状没有 text_frame，跳过")
                        continue
                else:
                    # 非组合框中的文本，使用保存的 paragraph 对象
                    self._restore_paragraph_format(target_obj, format_info, translated_text, original_text, shape_width, shape_height)
                # 确保文本框位置和大小不变（如果不是组合框中的形状）
                if not is_in_group and shape_left is not None:
                    shape.left = shape_left
                    shape.top = shape_top
                    shape.width = shape_width
                    shape.height = shape_height
            elif item_type == 'text_frame_simple':
                # 关键修复：对于组合框中的文本，需要从重新获取的形状中获取段落对象
                if is_in_group:
                    if hasattr(shape, "text_frame") and shape.text_frame:  # pyright: ignore
                        text_frame = shape.text_frame
                        if text_frame.paragraphs:
                            target_paragraph = text_frame.paragraphs[0]
                            self._restore_paragraph_format(target_paragraph, format_info, translated_text, original_text, shape_width, shape_height)
                        else:
                            print(f"警告: 组合框中的形状 text_frame 没有段落，跳过")
                            continue
                    else:
                        print(f"警告: 组合框中的形状没有 text_frame，跳过")
                        continue
                else:
                    # 非组合框中的文本，使用保存的 paragraph 对象
                    self._restore_paragraph_format(target_obj, format_info, translated_text, original_text, shape_width, shape_height)
                # 确保形状位置和大小不变（如果不是组合框中的形状）
                if not is_in_group and shape_left is not None:
                    shape.left = shape_left
                    shape.top = shape_top
                    shape.width = shape_width
                    shape.height = shape_height
            elif item_type == 'text_direct':
                # 直接设置文本（组合框和非组合框都适用）
                setattr(shape, "text", self._clean_xml_escapes(translated_text))  # pyright: ignore
                # 确保形状位置和大小不变（如果不是组合框中的形状）
                if not is_in_group and shape_left is not None:
                    shape.left = shape_left
                    shape.top = shape_top
                    shape.width = shape_width
                    shape.height = shape_height
            elif item_type == 'table_cell':
                # 关键修复：对于组合框中的表格，需要从重新获取的形状中获取单元格段落
                if is_in_group:
                    if hasattr(shape, "has_table") and shape.has_table:  # pyright: ignore
                        table = shape.table  # pyright: ignore
                        row_idx, cell_idx, para_idx_in_cell = para_idx
                        if row_idx < len(table.rows) and cell_idx < len(table.rows[row_idx].cells):
                            cell = table.rows[row_idx].cells[cell_idx]
                            if cell.text_frame and para_idx_in_cell < len(cell.text_frame.paragraphs):
                                target_paragraph = cell.text_frame.paragraphs[para_idx_in_cell]
                                self._restore_paragraph_format(target_paragraph, format_info, translated_text, original_text, shape_width, shape_height)
                            else:
                                print(f"警告: 组合框中的表格单元格段落索引超出范围，跳过")
                                continue
                        else:
                            print(f"警告: 组合框中的表格单元格索引超出范围，跳过")
                            continue
                    else:
                        print(f"警告: 组合框中的形状不是表格，跳过")
                        continue
                else:
                    # 非组合框中的表格，使用保存的 paragraph 对象
                    self._restore_paragraph_format(target_obj, format_info, translated_text, original_text, shape_width, shape_height)
            elif item_type == 'table_cell_direct':
                # 关键修复：对于组合框中的表格，需要从重新获取的形状中获取单元格
                if is_in_group:
                    if hasattr(shape, "has_table") and shape.has_table:  # pyright: ignore
                        table = shape.table  # pyright: ignore
                        row_idx, cell_idx = para_idx
                        if row_idx < len(table.rows) and cell_idx < len(table.rows[row_idx].cells):
                            cell = table.rows[row_idx].cells[cell_idx]
                            cell.text = self._clean_xml_escapes(translated_text)
                        else:
                            print(f"警告: 组合框中的表格单元格索引超出范围，跳过")
                            continue
                    else:
                        print(f"警告: 组合框中的形状不是表格，跳过")
                        continue
                else:
                    # 非组合框中的表格，使用保存的 cell 对象
                    target_obj.text = self._clean_xml_escapes(translated_text)
        
        print(f"PPTX翻译完成，正在保存...")
        self._update_progress(90, '正在保存文件...')
        prs.save(output_path)
        print(f"文件已保存到: {output_path}")
        self._update_progress(95, '文件保存完成')
    
    def _get_clean_text(self, cell):
        """防御性编程：安全地提取单元格文本，处理空值和空格"""
        if cell.value is None:
            return None
        # 转换所有类型为字符串
        text = str(cell.value).strip()
        return text if text else None  # 纯空格也会被视为 None，不触发 API
    
    def translate_xlsx(self, filepath, source_lang, target_lang, output_path):
        """
        ZIP级别Excel翻译：直接操作XML，完美保持格式
        不使用openpyxl保存，避免破坏原始XML结构
        """
        self._update_progress(15, '正在分析Excel文档...')
        
        import zipfile
        from lxml import etree
        import re
        
        # 读取原始Excel（ZIP格式）
        with zipfile.ZipFile(filepath, 'r') as zf:
            file_list = zf.namelist()
            
            # 找到所有worksheet XML
            worksheet_files = [f for f in file_list if f.startswith('xl/worksheets/sheet') and f.endswith('.xml') and '_rels' not in f]
            drawing_files = [f for f in file_list if f.startswith('xl/drawings/drawing') and f.endswith('.xml') and '_rels' not in f]
            # 关键：查找共享字符串文件（Excel文本通常存储在这里）
            shared_strings_file = 'xl/sharedStrings.xml' if 'xl/sharedStrings.xml' in file_list else None
            
            total_sheets = len(worksheet_files)
            print(f"Excel文档共 {total_sheets} 个工作表, {len(drawing_files)} 个drawing, sharedStrings: {shared_strings_file is not None}")
            
            # 收集所有需要翻译的文本
            texts_to_translate = []
            text_locations = []  # [(file, cell_coord, original_text, elem), ...]
            
            # 优先处理sharedStrings.xml（大多数Excel文本都在这里）
            # 核心优化：按 <si> 元素合并富文本片段，避免碎片化翻译
            if shared_strings_file:
                content = zf.read(shared_strings_file)
                root = etree.fromstring(content)
                
                ss_ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
                # 遍历 <si>（string item）元素，合并每个 <si> 内所有 <t> 文本
                for si_elem in root.findall(f'.//{ss_ns}si'):
                    t_elems = si_elem.findall(f'.//{ss_ns}t')
                    if not t_elems:
                        continue
                    # 合并所有 <t> 文本为完整字符串
                    combined = ''.join(t.text or '' for t in t_elems)
                    combined_stripped = combined.strip()
                    if combined_stripped and not self._is_english_or_number_only(combined_stripped):
                        texts_to_translate.append(combined_stripped)
                        # 存储 si_elem 引用，应用翻译时按 <si> 级别操作
                        text_locations.append((shared_strings_file, 'sharedString', combined_stripped, si_elem))
                
                print(f"从sharedStrings.xml收集到 {len(texts_to_translate)} 个文本（按<si>合并）")
            
            # 处理worksheet中的单元格（内联字符串）
            for idx, ws_file in enumerate(sorted(worksheet_files)):
                progress = 15 + int((idx / total_sheets) * 20) if total_sheets > 0 else 15
                self._update_progress(progress, f'正在分析第 {idx + 1}/{total_sheets} 个工作表...')
                
                content = zf.read(ws_file)
                root = etree.fromstring(content)
                
                # 查找所有单元格文本 <t> 标签
                ns = {'': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                for t_elem in root.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t'):
                    if t_elem.text and t_elem.text.strip():
                        text = t_elem.text.strip()
                        if not self._is_english_or_number_only(text):
                            texts_to_translate.append(text)
                            # 保存文本位置信息
                            cell = t_elem.getparent()
                            while cell is not None and cell.tag.split('}')[-1] != 'c':
                                cell = cell.getparent()
                            cell_coord = cell.get('r') if cell is not None else 'unknown'
                            text_locations.append((ws_file, cell_coord, text, t_elem))
            
            # 处理drawing中的文本框
            for drawing_file in drawing_files:
                content = zf.read(drawing_file)
                root = etree.fromstring(content)
                
                # 查找所有文本元素 <a:t>
                ns_a = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
                for t_elem in root.findall('.//a:t', ns_a):
                    if t_elem.text and t_elem.text.strip():
                        text = t_elem.text.strip()
                        if not self._is_english_or_number_only(text):
                            texts_to_translate.append(text)
                            text_locations.append((drawing_file, 'drawing', text, t_elem))
            
            if not texts_to_translate:
                print("Excel文档无需翻译的文本")
                # 直接复制原文件
                import shutil
                shutil.copy2(filepath, output_path)
                return
            
            print(f"Excel文档共收集到 {len(texts_to_translate)} 个文本需要翻译")
            self._update_progress(40, f'收集到 {len(texts_to_translate)} 个文本，开始批量翻译...')
            
            # 批量翻译
            translated_texts = self.translate_texts_batch(texts_to_translate, source_lang, target_lang)
            print(f"批量翻译完成，返回结果数量: {len(translated_texts)}")
            
            # 清理残留日文假名（目标语言为中文时）
            if target_lang in ('zh', 'zh-CN', 'zh-TW', 'chinese'):
                translated_texts = [self._clean_japanese_from_translation(t, target_lang) for t in translated_texts]
                print("已清理翻译结果中残留的日文假名")
            
            if len(translated_texts) != len(text_locations):
                print(f"⚠️ 翻译结果数量不匹配: 期望{len(text_locations)}, 实际{len(translated_texts)}")
                # 补齐缺失的翻译（使用原文）
                while len(translated_texts) < len(text_locations):
                    translated_texts.append(text_locations[len(translated_texts)][2])
            
            self._update_progress(80, '翻译完成，正在应用翻译结果...')
            
            # 翻译后验证：检测残留日文假名，超阈值的重试翻译
            if target_lang in ('zh', 'zh-CN', 'zh-TW', 'chinese'):
                needs_retry_indices = []
                for i, t in enumerate(translated_texts):
                    if t and len(t) > 0:
                        kana_count = len(re.findall(r'[\u3040-\u309f\u30a0-\u30ff]', t))
                        if kana_count > 0 and kana_count / len(t) > 0.15:
                            needs_retry_indices.append(i)
                if needs_retry_indices:
                    print(f"检测到 {len(needs_retry_indices)} 个文本仍含大量日文假名，重试翻译...")
                    retry_texts = [texts_to_translate[i] for i in needs_retry_indices]
                    retry_results = self.translate_texts_batch(retry_texts, 'ja', target_lang)
                    for j, idx in enumerate(needs_retry_indices):
                        if j < len(retry_results):
                            cleaned = self._clean_japanese_from_translation(retry_results[j], target_lang)
                            translated_texts[idx] = cleaned
                    print(f"重试翻译完成，处理了 {len(needs_retry_indices)} 个文本")
            
            # 创建翻译映射 {原文: 译文}，用于文本匹配
            translation_map_by_text = {}
            for i, (file, coord, orig, elem) in enumerate(text_locations):
                if i < len(translated_texts):
                    translation_map_by_text[orig] = translated_texts[i]
            
            # 准备输出ZIP
            output_files = {}
            modified_files = set()
            
            # 应用翻译到sharedStrings.xml（最重要！）
            # 按 <si> 级别应用：翻译文本写入第一个 <t>，清空其余 <t>
            if shared_strings_file:
                content = zf.read(shared_strings_file)
                root = etree.fromstring(content)
                
                ss_ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
                for si_elem in root.findall(f'.//{ss_ns}si'):
                    t_elems = si_elem.findall(f'.//{ss_ns}t')
                    if not t_elems:
                        continue
                    # 合并所有 <t> 文本，与收集阶段相同的逻辑
                    combined = ''.join(t.text or '' for t in t_elems).strip()
                    if combined in translation_map_by_text:
                        translated = translation_map_by_text[combined]
                        # 将翻译结果写入第一个 <t>，清空其余 <t>
                        t_elems[0].text = translated
                        for t in t_elems[1:]:
                            t.text = ''
                        modified_files.add(shared_strings_file)
                
                output_files[shared_strings_file] = etree.tostring(root, encoding='UTF-8', xml_declaration=True)
            
            # 应用翻译到worksheet（内联字符串）
            for ws_file in worksheet_files:
                content = zf.read(ws_file)
                root = etree.fromstring(content)
                
                for t_elem in root.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t'):
                    if t_elem.text and t_elem.text.strip():
                        orig_text = t_elem.text.strip()
                        if orig_text in translation_map_by_text:
                            t_elem.text = translation_map_by_text[orig_text]
                            modified_files.add(ws_file)
                
                # 保存修改后的XML
                output_files[ws_file] = etree.tostring(root, encoding='UTF-8', xml_declaration=True)
            
            # 应用翻译到drawing
            for drawing_file in drawing_files:
                content = zf.read(drawing_file)
                root = etree.fromstring(content)
                
                ns_a = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
                for t_elem in root.findall('.//a:t', ns_a):
                    if t_elem.text and t_elem.text.strip():
                        orig_text = t_elem.text.strip()
                        if orig_text in translation_map_by_text:
                            t_elem.text = translation_map_by_text[orig_text]
                            modified_files.add(drawing_file)
                
                # 保存修改后的XML
                output_files[drawing_file] = etree.tostring(root, encoding='UTF-8', xml_declaration=True)
            
            # 复制所有其他文件
            for file in file_list:
                if file not in output_files:
                    output_files[file] = zf.read(file)
        
        self._update_progress(90, '正在保存文件...')
        
        # 写入输出ZIP
        with zipfile.ZipFile(output_path, 'w', zipfile.ZIP_DEFLATED) as zf_out:
            for file, content in output_files.items():
                zf_out.writestr(file, content)
        
        print(f"Excel文档翻译完成，已保存到: {output_path}")
        print(f"修改了 {len(modified_files)} 个文件")
        self._update_progress(95, '文件保存完成')
    
    def _translate_excel_drawings_v2(self, original_filepath, output_filepath, source_lang, target_lang, original_graphics):
        """翻译 Excel 文件中的文本框并恢复所有图形元素（V2优化版）
        
        完整恢复openpyxl丢失的所有内容：
        1. drawings/*.xml 和 drawings/_rels/*.xml.rels
        2. media/* (所有图片文件)
        3. worksheets/_rels/*.xml.rels (drawing和image引用)
        4. printerSettings, oleObjects等
        
        Args:
            original_filepath: 原始 Excel 文件路径
            output_filepath: 输出 Excel 文件路径
            source_lang: 源语言
            target_lang: 目标语言
            original_graphics: 预先提取的原始图形资源
        
        Returns:
            翻译的文本数量
        """
        import zipfile
        from lxml import etree
        
        # 定义 DrawingML 命名空间
        namespaces = {
            'xdr': 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing',
            'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'
        }
        
        translated_count = 0
        
        try:
            # 找出所有 drawing XML 文件
            drawing_files = [name for name in original_graphics.keys() 
                           if name.endswith('.xml') and 'drawing' in name.lower() and 'vml' not in name.lower()]
            
            if not drawing_files:
                print("  未发现 drawing 文件，直接恢复所有图形资源")
            else:
                print(f"  发现 {len(drawing_files)} 个 drawing 文件")
                
                # 收集所有需要翻译的文本
                texts_to_translate = []
                text_info_list = []  # [(drawing_file, elem_index, original_text), ...]
                
                for drawing_file in drawing_files:
                    content = original_graphics[drawing_file]
                    root = etree.fromstring(content)
                    
                    # 查找所有文本元素 <a:t>
                    text_elements = root.findall('.//a:t', namespaces)
                    
                    for idx, elem in enumerate(text_elements):
                        if elem.text and elem.text.strip():
                            text = elem.text.strip()
                            # 跳过纯英文/数字
                            if not self._is_english_or_number_only(text):
                                texts_to_translate.append(text)
                                text_info_list.append((drawing_file, idx, text))
                
                if texts_to_translate:
                    print(f"  收集到 {len(texts_to_translate)} 个文本框文本需要翻译")
                    
                    # 批量翻译
                    translated_texts = self.translate_texts_batch(texts_to_translate, source_lang, target_lang)
                    
                    # 创建翻译映射
                    translation_map = {}
                    for i, (df, idx, orig) in enumerate(text_info_list):
                        if i < len(translated_texts):
                            translation_map[(df, idx)] = translated_texts[i]
                            translated_count += 1
                    
                    # 修改 drawing 文件中的文本
                    for drawing_file in drawing_files:
                        content = original_graphics[drawing_file]
                        root = etree.fromstring(content)
                        
                        # 查找所有文本元素并替换
                        text_elements = root.findall('.//a:t', namespaces)
                        
                        for idx, elem in enumerate(text_elements):
                            if (drawing_file, idx) in translation_map:
                                elem.text = translation_map[(drawing_file, idx)]
                        
                        # 保存修改后的 XML
                        original_graphics[drawing_file] = etree.tostring(
                            root, 
                            encoding='UTF-8', 
                            xml_declaration=True,
                            standalone=True
                        )
            
            # 读取输出文件的所有内容
            output_files = {}
            with zipfile.ZipFile(output_filepath, 'r') as zf:
                for name in zf.namelist():
                    output_files[name] = zf.read(name)
            
            # 将原始图形资源添加到输出文件（覆盖openpyxl保存的不完整版本）
            for name, content in original_graphics.items():
                output_files[name] = content
            
            print(f"  恢复了 {len(original_graphics)} 个图形相关文件")
            
            # 写回输出文件
            with zipfile.ZipFile(output_filepath, 'w', zipfile.ZIP_DEFLATED) as zf:
                for name, content in output_files.items():
                    zf.writestr(name, content)
                        
        except Exception as e:
            print(f"  ⚠️ 处理 Excel 图形元素时出错: {e}")
            import traceback
            traceback.print_exc()
        
        return translated_count
    
    def _translate_excel_drawings(self, original_filepath, output_filepath, source_lang, target_lang):
        """翻译 Excel 文件中的文本框（drawings）
        
        从原始文件中读取 drawings 内容，翻译后写入到输出文件中。
        这是因为 openpyxl 保存时可能会丢失 drawings 内容。
        
        Args:
            original_filepath: 原始 Excel 文件路径
            output_filepath: 输出 Excel 文件路径
            source_lang: 源语言
            target_lang: 目标语言
        
        Returns:
            翻译的文本数量
        """
        import zipfile
        import tempfile
        import shutil
        from lxml import etree
        
        # 定义 DrawingML 命名空间
        namespaces = {
            'xdr': 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing',
            'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'
        }
        
        translated_count = 0
        
        try:
            # 从原始文件读取 drawing 和 media 相关内容
            original_resources = {}  # {文件名: 内容}
            drawing_files = []
            
            with zipfile.ZipFile(original_filepath, 'r') as zf:
                for name in zf.namelist():
                    # 收集 drawing 相关文件
                    if 'drawings/' in name.lower():
                        original_resources[name] = zf.read(name)
                        if name.endswith('.xml') and 'drawing' in name.lower():
                            drawing_files.append(name)
                    # 收集 media 文件（图片）
                    elif 'media/' in name.lower():
                        original_resources[name] = zf.read(name)
                    # 收集 worksheet rels 文件（包含 drawing 和 image 引用）
                    elif 'worksheets/_rels/' in name.lower():
                        original_resources[name] = zf.read(name)
            
            if not drawing_files:
                return 0
            
            print(f"  发现 {len(drawing_files)} 个 drawing 文件")
            
            # 收集所有需要翻译的文本
            texts_to_translate = []
            text_info_list = []  # [(drawing_file, elem_index, original_text), ...]
            
            for drawing_file in drawing_files:
                content = original_resources[drawing_file]
                root = etree.fromstring(content)
                
                # 查找所有文本元素 <a:t>
                text_elements = root.findall('.//a:t', namespaces)
                
                for idx, elem in enumerate(text_elements):
                    if elem.text and elem.text.strip():
                        text = elem.text.strip()
                        # 跳过纯英文/数字
                        if not self._is_english_or_number_only(text):
                            texts_to_translate.append(text)
                            text_info_list.append((drawing_file, idx, text))
            
            if not texts_to_translate:
                # 即使没有需要翻译的文本，也要恢复 drawings 和 media
                pass
            else:
                print(f"  收集到 {len(texts_to_translate)} 个文本框文本需要翻译")
                
                # 批量翻译
                translated_texts = self.translate_texts_batch(texts_to_translate, source_lang, target_lang)
                
                # 创建翻译映射
                translation_map = {}
                for i, (df, idx, orig) in enumerate(text_info_list):
                    if i < len(translated_texts):
                        translation_map[(df, idx)] = translated_texts[i]
                        translated_count += 1
                
                # 修改 drawing 文件中的文本
                for drawing_file in drawing_files:
                    content = original_resources[drawing_file]
                    root = etree.fromstring(content)
                    
                    # 查找所有文本元素并替换
                    text_elements = root.findall('.//a:t', namespaces)
                    
                    for idx, elem in enumerate(text_elements):
                        if (drawing_file, idx) in translation_map:
                            elem.text = translation_map[(drawing_file, idx)]
                    
                    # 保存修改后的 XML
                    original_resources[drawing_file] = etree.tostring(
                        root, 
                        encoding='UTF-8', 
                        xml_declaration=True,
                        standalone=True
                    )
            
            # 读取输出文件的所有内容
            output_files = {}
            with zipfile.ZipFile(output_filepath, 'r') as zf:
                for name in zf.namelist():
                    output_files[name] = zf.read(name)
            
            # 将翻译后的 drawings 和原始 media/rels 添加到输出文件（覆盖已有的）
            for name, content in original_resources.items():
                output_files[name] = content
            
            # 写回输出文件
            with zipfile.ZipFile(output_filepath, 'w', zipfile.ZIP_DEFLATED) as zf:
                for name, content in output_files.items():
                    zf.writestr(name, content)
                        
        except Exception as e:
            print(f"  ⚠️ 处理 Excel 文本框时出错: {e}")
            import traceback
            traceback.print_exc()
        
        return translated_count
    
    def _translate_pdf_with_babeldoc(self, filepath, source_lang, target_lang, output_path):
        """使用 BabelDOC 翻译 PDF 文档
        
        BabelDOC 是专业的 PDF 科学论文翻译库，能够：
        - 完美保留公式、图表、表格
        - 高质量的文档布局分析
        - 支持双语对照输出
        - 使用与系统相同的 LLM API 配置
        """
        if not BABELDOC_AVAILABLE:
            raise Exception("BabelDOC 未安装")
        
        if not SILICONFLOW_API_KEY:
            raise Exception("未配置 SILICONFLOW_API_KEY")
        
        # 语言代码映射（BabelDOC 使用标准语言代码）
        lang_map = {
            'zh': 'zh-CN',
            'zh-CN': 'zh-CN', 
            'zh-TW': 'zh-TW',
            'en': 'en',
            'ja': 'ja',
            'ko': 'ko',
            'fr': 'fr',
            'de': 'de',
            'es': 'es',
            'ru': 'ru',
            'auto': 'en',  # BabelDOC 不支持 auto，默认为英文
        }
        
        lang_in = lang_map.get(source_lang, source_lang)
        lang_out = lang_map.get(target_lang, target_lang)
        
        # 获取动态 LLM 配置
        llm_config = self._get_llm_config()
        llm_model = llm_config.get('model', SILICONFLOW_MODEL)
        llm_base_url = llm_config.get('base_url', SILICONFLOW_BASE_URL)
        llm_api_key = llm_config.get('api_key', SILICONFLOW_API_KEY)
        
        print(f"📄 使用 BabelDOC 翻译 PDF: {filepath}")
        print(f"   源语言: {lang_in}, 目标语言: {lang_out}")
        print(f"   模型: {llm_model}")
        self._update_progress(5, '正在初始化 BabelDOC...')
        
        # 创建临时工作目录
        temp_dir = tempfile.mkdtemp(prefix='babeldoc_')
        output_dir = tempfile.mkdtemp(prefix='babeldoc_out_')
        
        try:
            # 1. 创建翻译器（使用动态配置的 LLM API）
            translator = OpenAITranslator(
                lang_in=lang_in,
                lang_out=lang_out,
                model=llm_model,
                base_url=llm_base_url,
                api_key=llm_api_key,
                ignore_cache=False,
            )
            
            self._update_progress(10, '正在加载文档布局模型...')
            
            # 2. 加载文档布局模型
            doc_layout_model = DocLayoutModel.load_available()
            
            self._update_progress(15, '正在配置翻译参数...')
            
            # 3. 创建翻译配置
            translation_config = TranslationConfig(
                translator=translator,
                input_file=str(filepath),
                lang_in=lang_in,
                lang_out=lang_out,
                doc_layout_model=doc_layout_model,
                output_dir=output_dir,
                working_dir=temp_dir,
                no_dual=True,  # 只输出单语版本
                no_mono=False,
                qps=4,  # 每秒请求数
                pool_max_workers=8,
                watermark_output_mode=WatermarkOutputMode.NoWatermark,  # 不添加水印
                skip_clean=False,
                debug=False,
                report_interval=0.5,
                min_text_length=3,
                auto_extract_glossary=False,  # 禁用自动术语提取以加快速度
            )
            
            self._update_progress(20, '开始翻译 PDF...')
            
            # 4. 创建进度监视器回调
            class BabelDocProgressCallback:
                def __init__(self, update_func):
                    self.update_func = update_func
                    self.last_progress = 20
                
                def __call__(self, **kwargs):
                    # BabelDOC 使用 kwargs 传递进度信息
                    event_type = kwargs.get('type', '')
                    if event_type == 'progress_update':
                        overall_progress = kwargs.get('overall_progress', 0)
                        stage = kwargs.get('stage', '')
                        # 映射进度：20% - 85%
                        mapped_progress = 20 + int(overall_progress * 0.65)
                        if mapped_progress > self.last_progress:
                            self.last_progress = mapped_progress
                            self.update_func(mapped_progress, f'正在翻译: {stage}')
            
            progress_callback = BabelDocProgressCallback(self._update_progress)
            
            # 5. 执行翻译（同步方式）
            from babeldoc.format.pdf.high_level import get_translation_stage
            
            stages = get_translation_stage(translation_config)
            pm = ProgressMonitor(
                stages,
                progress_change_callback=progress_callback,
                report_interval=0.5,
            )
            
            result = do_translate(pm, translation_config)
            
            self._update_progress(85, '翻译完成，正在保存文件...')
            
            # 6. 复制输出文件
            mono_pdf_path = result.mono_pdf_path
            if mono_pdf_path and Path(mono_pdf_path).exists():
                shutil.copy2(mono_pdf_path, output_path)
                print(f"   PDF 翻译完成，已保存到: {output_path}")
            else:
                # 尝试查找输出文件
                for f in Path(output_dir).glob('*.pdf'):
                    if 'mono' in f.name.lower() or 'translated' in f.name.lower():
                        shutil.copy2(f, output_path)
                        print(f"   PDF 翻译完成，已保存到: {output_path}")
                        break
                else:
                    # 如果没找到，复制任意 PDF
                    pdf_files = list(Path(output_dir).glob('*.pdf'))
                    if pdf_files:
                        shutil.copy2(pdf_files[0], output_path)
                        print(f"   PDF 翻译完成，已保存到: {output_path}")
                    else:
                        raise Exception("BabelDOC 未生成输出文件")
            
            self._update_progress(95, '文件保存完成')
            
        finally:
            # 7. 清理临时目录
            try:
                shutil.rmtree(temp_dir, ignore_errors=True)
                shutil.rmtree(output_dir, ignore_errors=True)
            except:
                pass
    
    def _translate_pdf_with_pdf2zh(self, filepath, source_lang, target_lang, output_path):
        """使用 PDFMathTranslate (pdf2zh) API 翻译 PDF 文档
        
        这是一个专业的科学 PDF 翻译工具，能够：
        - 完美保留公式、图表、目录和注释
        - 支持多种翻译服务
        - 提供双语对照和单语翻译结果
        """
        # 语言代码映射（pdf2zh 使用 Google 翻译的语言代码）
        lang_map = {
            'zh': 'zh-CN',
            'zh-CN': 'zh-CN', 
            'zh-TW': 'zh-TW',
            'en': 'en',
            'ja': 'ja',
            'ko': 'ko',
            'fr': 'fr',
            'de': 'de',
            'es': 'es',
            'ru': 'ru',
            'auto': 'auto',
        }
        
        lang_in = lang_map.get(source_lang, source_lang)
        lang_out = lang_map.get(target_lang, target_lang)
        
        # 自动检测源语言时使用 'auto'
        if source_lang == 'auto' or not source_lang:
            lang_in = 'auto'
        
        print(f"📄 使用 PDFMathTranslate 翻译 PDF: {filepath}")
        print(f"   源语言: {lang_in}, 目标语言: {lang_out}")
        self._update_progress(10, '正在连接 PDFMathTranslate 服务...')
        
        try:
            # 1. 提交翻译任务
            with open(filepath, 'rb') as f:
                files = {'file': (os.path.basename(filepath), f, 'application/pdf')}
                data = {
                    'data': json.dumps({
                        'lang_in': lang_in,
                        'lang_out': lang_out,
                        'service': 'silicon',  # 使用硅基流动 API
                        'thread': 8,  # 增加线程数提高翻译速度
                    })
                }
                
                response = requests.post(
                    f"{PDF2ZH_API_URL}/v1/translate",
                    files=files,
                    data=data,
                    timeout=60
                )
                response.raise_for_status()
                task_info = response.json()
                task_id = task_info.get('id')
                
                if not task_id:
                    raise Exception(f"未获取到任务ID: {task_info}")
                
                print(f"   任务已提交，ID: {task_id}")
                self._update_progress(15, f'翻译任务已提交，ID: {task_id[:8]}...')
            
            # 2. 轮询等待翻译完成
            max_wait_time = 600  # 最多等待10分钟
            poll_interval = 3  # 每3秒检查一次
            waited_time = 0
            
            while waited_time < max_wait_time:
                time.sleep(poll_interval)
                waited_time += poll_interval
                
                status_response = requests.get(
                    f"{PDF2ZH_API_URL}/v1/translate/{task_id}",
                    timeout=30
                )
                status_response.raise_for_status()
                status_info = status_response.json()
                
                state = status_info.get('state', '')
                
                if state == 'SUCCESS':
                    print(f"   翻译完成！")
                    self._update_progress(80, '翻译完成，正在下载结果...')
                    break
                elif state == 'FAILURE':
                    raise Exception(f"翻译任务失败: {status_info}")
                elif state == 'PROGRESS':
                    info = status_info.get('info', {})
                    n = info.get('n', 0)
                    total = info.get('total', 1)
                    progress = 15 + int((n / total) * 60) if total > 0 else 15
                    self._update_progress(progress, f'正在翻译第 {n}/{total} 页...')
                    print(f"   翻译进度: {n}/{total} 页")
                else:
                    # PENDING 或其他状态
                    self._update_progress(15, f'等待翻译开始... ({waited_time}s)')
            else:
                raise Exception(f"翻译超时（等待了 {max_wait_time} 秒）")
            
            # 3. 下载翻译结果（单语版本）
            self._update_progress(85, '正在下载翻译结果...')
            result_response = requests.get(
                f"{PDF2ZH_API_URL}/v1/translate/{task_id}/mono",
                timeout=120
            )
            result_response.raise_for_status()
            
            # 4. 保存翻译结果
            self._update_progress(90, '正在保存文件...')
            with open(output_path, 'wb') as f:
                f.write(result_response.content)
            
            print(f"   PDF 翻译完成，已保存到: {output_path}")
            self._update_progress(95, '文件保存完成')
            
            # 5. 清理任务（可选）
            try:
                requests.delete(f"{PDF2ZH_API_URL}/v1/translate/{task_id}", timeout=10)
            except:
                pass  # 忽略清理错误
            
        except requests.exceptions.ConnectionError as e:
            raise Exception(f"无法连接到 PDFMathTranslate 服务 ({PDF2ZH_API_URL}): {e}")
        except requests.exceptions.Timeout as e:
            raise Exception(f"PDFMathTranslate 服务请求超时: {e}")
        except Exception as e:
            raise Exception(f"PDFMathTranslate 翻译失败: {e}")
    
    def translate_pdf(self, filepath, source_lang, target_lang, output_path):
        """翻译PDF文档 - 仅使用 BabelDOC
        """
        if not BABELDOC_AVAILABLE:
            raise Exception("BabelDOC 未安装，无法翻译 PDF")
        
        # 直接使用 BabelDOC，不回退到其他方案
        self._translate_pdf_with_babeldoc(filepath, source_lang, target_lang, output_path)
    
    def translate(self, filepath, source_lang='auto', target_lang='zh'):
        """主翻译方法"""
        # 防御性检查：确保文件路径包含扩展名
        if '.' not in filepath:
            raise ValueError(f"文件路径缺少扩展名: {filepath}")
        
        parts = filepath.rsplit('.', 1)
        if len(parts) < 2 or not parts[1]:
            raise ValueError(f"无法从文件路径提取扩展名: {filepath}")
        
        file_ext = parts[1].lower()
        output_dir = 'outputs'
        os.makedirs(output_dir, exist_ok=True)
        
        filename = os.path.basename(filepath)
        output_path = os.path.join(output_dir, f"translated_{filename}")
        
        if file_ext == 'docx':
            self.translate_docx(filepath, source_lang, target_lang, output_path)
        elif file_ext == 'pptx':
            self.translate_pptx(filepath, source_lang, target_lang, output_path)
        elif file_ext == 'xlsx':
            self.translate_xlsx(filepath, source_lang, target_lang, output_path)
        elif file_ext == 'pdf':
            self.translate_pdf(filepath, source_lang, target_lang, output_path)
        else:
            raise ValueError(f"不支持的文件格式: {file_ext}")
        
        return output_path
