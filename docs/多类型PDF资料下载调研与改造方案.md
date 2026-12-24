# 多类型 PDF 资料下载调研与改造方案

> 基线版本：`2.13.16`（当前 `main` 提交 `3c1c18e`）
> 状态：调研与方案文档，尚未修改业务代码
> 目的：在另一台电脑上直接按本文档落地实现，无需重新调研商城接口

---

## 1. 背景与调研结论

用户在立创商城查看物料资料时，发现规格书页面顶部还有以下资料标签：

- 规格书
- 认证资料
- 参考设计
- 行业信息（部分物料存在）

当前软件的数据手册预览与 PDF 下载只处理规格书（`pdf_property`）。

### 1.1 调研结论摘要

1. **没有发现独立的公开 JSON API**。
2. 但资料列表直接嵌在商城公开页面的 `__NEXT_DATA__` 中，无需登录即可读取：
   - 商品详情页：`https://item.szlcsc.com/{productId}.html`
   - 资料查看页：`https://item.szlcsc.com/datasheet/{model}/{productId}.html`
3. **商品详情页的数据已经足够**：
   - 当前应用解析商品详情页时，已经拿到 `props.pageProps.webData.productRecord.fileTypeVOList`。
   - 该列表已包含规格书、认证资料、参考设计、行业信息等全部分组。
   - 因此**不需要新增对 `/datasheet/...` 页面的请求**。
4. 现有代码明确只取 `pdf_property`，这是原先的设计选择，不是接口缺失。
5. 各分组 PDF 的原始 `fileUrl` 可直接下载：
   - 使用 `https://atta.szlcsc.com` + `/upload/public/pdf/source/...`
   - 实测返回 `application/pdf` 和 `%PDF-1.x`。
   - `urlSign` 不是下载必需项；商品详情页没有签名也能正常下载。
6. LCSC International 商品页只有 `pdfUrl`（规格书），不提供认证资料 / 参考设计的结构化字段。
7. 结论：**可行，收益主要来自认证资料与参考设计；建议做成默认关闭的可选下载范围，保持“仅规格书”为默认行为。**

---

## 2. 调研证据

### 2.1 商城页面结构

资料查看页 `__NEXT_DATA__`：

```text
props.pageProps.datasheetData.fileTypeVOList
```

商品详情页 `__NEXT_DATA__`：

```text
props.pageProps.webData.productRecord.fileTypeVOList
```

两处都包含分组：

| `fileType` | 含义 |
|---|---|
| `pdf_property` | 规格书 |
| `certification_data_property` | 认证资料 |
| `reference_designs_property` | 参考设计 |
| `industry_information` | 行业信息 |

每个分组内 `detailVOList` 的条目字段：

```json
{
  "fileName": "全量通用_REACH认证_3PEAK(思瑞浦).pdf",
  "fileUrl": "/upload/public/pdf/source/20260519/1020CF6622EDAFCB0B48A252C4333257.pdf",
  "linkAddress": null,
  "urlSign": "?Expires=...&Signature=..."
}
```

商品详情页的条目通常没有 `urlSign`；`fileUrl` 已经可直接下载。

### 2.2 样本覆盖

| 物料 | 规格书 | 认证资料 | 参考设计 | 行业信息 |
|---|---:|---:|---:|---:|
| TP2311-TR / C116439 | 1 | 4 | 10 | 0 |
| C2040 | 1 | 1 | 0 | 0 |
| C20197 | 1 | 4 | 0 | 1 |
| C163691 | 1 | 0 | 0 | 0 |
| C5879483 | 1 | 7 | 0 | 0 |

注意：

- 认证资料覆盖率较高，但有些是**品牌级证书**（如思瑞浦 ISO 认证），并非单颗料专属。
- 参考设计多为通用应用笔记，数量可能较多（样本中 10 份）。
- 同名不同版本文件存在，例如两张不同上传日期的 ISO 认证文件。
- 没有任何附加资料的物料很常见，不应把“无认证资料”当作异常。

### 2.3 下载实测

测试 URL 形式：

```text
https://atta.szlcsc.com/upload/public/pdf/source/20190725/C116439_F96CC6E1BDDE2A7469A75C7A3F5E485F.pdf
```

三类分组均实测：

- HTTP `206`（Range 请求）
- `Content-Type: application/pdf`
- 内容开头为 `%PDF-1.5` 或 `%PDF-1.7`

带签名的 `fileUrl + urlSign` 同样有效，但不需要依赖签名。

---

## 3. 当前实现定位

### 3.1 资料解析与目录详情

`app/lcsc3d/services/store.py`

- `product_page(html, expected_part)`：解析商品详情页 `__NEXT_DATA__`。
- `datasheet_urls(data)`：当前只读取 `fileType == 'pdf_property'`。
- `datasheet_product(part, cancelled)`：解析数据手册链路，支持：
  - 国内商城商品页
  - 官方 EDA API 解析商品 ID
  - LCSC International 回退

说明：`datasheet_urls()` 的注释明确写明“不读取证书或 PCN 文件”，这是原行为，需要保留兼容语义。

### 3.2 PDF 下载

`app/lcsc3d/services/pdf_download.py`

- `DatasheetBatch.product(part)`：调用 `StoreClient().datasheet_product(...)`。
- `DatasheetBatch.download(...)`：
  - 读取 `product.get('datasheets', [])`
  - 下载并校验 PDF
  - 保存到 `PDF/{part}_{title}.pdf`（多份时追加 `_01`、`_02`）
  - 通过 `validate_pdf()` 校验完整 PDF
  - 失败时标记部分完成 / 失败
  - 缺少规格书时写入 `PDF/缺少pdf元件型号.txt`

### 3.3 导出选项与设置

`app/lcsc3d/services/backend.py`

- `Options` dataclass，包含 `formats`、`bom`、`split_symbols` 等。
- 下载流程通过 `datasheet_product` 获取 PDF 信息。

`app/lcsc3d/ui/main.py`

- `self.pdf_box`：PDF 数据手册开关。
- `export_options()`：构造 `Options`。
- `_restore_settings()` / `save_settings()`：设置持久化。
- `preview_mode == 'pdf'` 的数据手册预览独立于批量 PDF 下载。

### 3.4 现有测试

相关测试模块：

- `app/tests/test_pdf_download.py`
- `app/tests/test_pdf_ui.py`
- `app/tests/test_pdf_preview.py`
- `app/tests/test_store_network.py`
- `app/tests/test_settings.py`

---

## 4. 目标与非目标

### 4.1 目标

- 从现有商品详情页解析`分类 PDF 资料`，不新增对资料查看页的抓取。
- 支持按资料范围下载：
  - 默认：仅规格书（保持现有行为）。
  - 可选：规格书 + 认证资料。
  - 可选：全部 PDF 资料（规格书 + 认证资料 + 参考设计 + 行业信息）。
- 保持现有规格书下载路径、缺少报告、日志和界面行为兼容。
- 在日志中可诊断每类资料数量与下载结果，不记录敏感内容。

### 4.2 非目标

- 不改变数据手册预览页的默认文件选择（仍预览规格书）。
- 不抓取商城网页中的其他非 PDF 资源。
- 不处理无 `fileTypeVOList` 的异常结构页面。
- 不尝试自动去重跨物料的品牌级证书（先按单物料 URL 去重）。
- 不改动国际站资料能力。

---

## 5. 详细改造方案

### 5.1 数据层：解析分类 PDF 附件

建议在 `store.py` 中新增常量与解析函数，避免改变 `datasheet_urls()` 的既有语义。

建议结构：

```python
PDF_ATTACHMENT_GROUPS = {
    'pdf_property': 'datasheet',
    'certification_data_property': 'certification',
    'reference_designs_property': 'reference',
    'industry_information': 'industry',
}
```

新增函数示例（具体命名可结合现有风格调整）：

```python
def pdf_attachments(data):
    """Return categorized PDF attachments from the official product page data."""
    record = data.get('productRecord') or {}
    groups = record.get('fileTypeVOList', [])
    result = []
    seen = set()
    for group in groups:
        if not isinstance(group, dict):
            continue
        category = PDF_ATTACHMENT_GROUPS.get(group.get('fileType'))
        if not category:
            continue
        rows = group.get('detailVOList')
        if not isinstance(rows, list):
            continue
        for file in rows:
            if not isinstance(file, dict):
                continue
            url = _attachment_url(file)
            if not url or url in seen:
                continue
            name = str(file.get('fileName') or '').strip()
            seen.add(url)
            result.append({
                'category': category,
                'name': name,
                'url': url,
            })
    return result
```

URL 解析规则：

1. 优先 `linkAddress`，其次 `fileUrl`。
2. 以 `http://` / `https://` 开头且通过现有 `public_url()` 校验的地址直接使用。
3. `/upload/public/pdf/` 开头的相对路径补全为 `https://atta.szlcsc.com` + 路径。
4. 只接受前两项公网域名规则；不读取 `urlSign` 也可。
5. 建议同时限制文件扩展名：
   - `fileName` / URL 路径以 `.pdf` 结尾才收录。
   - 双保险：下载端仍使用 `validate_pdf()` 校验内容。
6. 按规范化 URL 去重，保留首次出现顺序。

`product_page()` 中增加：

```python
product['datasheets'] = datasheet_urls(data)       # 保持仅 pdf_property
product['datasheet'] = next(iter(product['datasheets']), '')
product['pdf_attachments'] = pdf_attachments(data)  # 新增分类附件
```

`datasheets` 保持原样，避免破坏：

- 数据手册预览
- 旧测试
- 国际站回退结构
- 现有 PDF 下载默认行为

### 5.2 `Options` 与设置

在 `app/lcsc3d/services/backend.py` 的 `Options` 中新增字段：

```python
pdf_scope: str = 'datasheet'
```

约定值：

| 值 | 下载资料 |
|---|---|
| `datasheet` | 仅规格书（默认） |
| `datasheet_certification` | 规格书 + 认证资料 |
| `all` | 规格书 + 认证资料 + 参考设计 + 行业信息 |

在 `main.py`：

- 在 `下载内容` 的 `self.pdf_box` 旁增加下拉框，例如：

  ```text
  PDF 资料范围：[仅规格书 ▼]
  ```

- 选项文本建议：

  - `仅规格书`
  - `规格书 + 认证资料`
  - `全部 PDF 资料`

- 仅当 `pdf_box` 勾选时启用；未勾选时保持可见但禁用，或随布局隐藏。
- 保存与恢复设置：

  - `save_settings()` 增加 `'pdf_scope': self.pdf_scope_box.currentData()`。
  - `_restore_settings()` 读取并回退到 `'datasheet'`。
  - 合法值白名单校验，非法值回退默认。
- `export_options()` 传入 `pdf_scope=...`。
- 保持 `Options.formats == ('PDF',)` 的 `__post_init__` 逻辑不变。

### 5.3 下载逻辑

在 `pdf_download.py` 中增加附件选择与分类处理。

建议在 `DatasheetBatch` 中新增方法：

```python
def _selected_attachments(self, product, scope):
    attachments = product.get('pdf_attachments') or []
    allowed = {'datasheet'}
    if scope == 'datasheet_certification':
        allowed |= {'certification'}
    elif scope == 'all':
        allowed |= {'certification', 'reference', 'industry'}
    selected = [item for item in attachments
                if item.get('category') in allowed]
    if not any(item.get('category') == 'datasheet' for item in selected):
        # 兼容旧数据或缺 pdf_attachments 的返回
        for url in product.get('datasheets', []):
            selected.insert(0, {'category': 'datasheet', 'name': '', 'url': url})
    return selected
```

兼容策略：

- 若商品页未提供 `pdf_attachments`，回退到现有 `product['datasheets']`。
- 旧逻辑、国际站回退、假数据 API 均能继续工作。

`download()` 建议：

1. 根据 `scope` 拿到选中附件列表。
2. 将 `datasheet` 类别优先级放在最前。
3. 每个附件依次调用现有 `self.payload(url, progress)`。
4. 规格书文件名保持原规则：

   ```text
   PDF/{part}_{title}.pdf
   ```

5. 非规格书按类别分目录保存：

   ```text
   PDF/认证资料/{part}_{safe_name}.pdf
   PDF/参考设计/{part}_{safe_name}.pdf
   PDF/行业信息/{part}_{safe_name}.pdf
   ```

   其中 `safe_name` 来自附件 `fileName`，去扩展名后经 `safe_filename` 处理；为空时用：

   ```text
   认证资料_01.pdf
   参考设计_01.pdf
   ```

6. 同名文件自动追加 `_02`、`_03`，避免覆盖。
7. 已有 `MAX_PDF_BYTES`、缓存、重试、取消、`validate_pdf()` 全部复用。
8. 防止极端数量 / 体积：
   - 建议每个非规格书类别上限，例如 30 份或单类累计 256 MiB。
   - 超过上限记录日志并在 `message` 中提示截断，不影响其他类别。
   - 该上限需做成常量，便于后续调整。
9. 结果状态：

   - 成功下载任意文件：`result.files` 追加路径。
   - 单文件失败：保留已成功文件，状态按现有“部分完成 / 失败”逻辑。
   - `pdf_status` 建议仍以规格书为主要状态：
     - 规格书成功或附加资料部分成功：`success` / `failed` 按现有错误集合逻辑。
     - 规格书缺失但无附加资料：`missing`，沿用缺少报告。
     - 规格书缺失但有认证资料：建议状态可下载成功，但是否写缺少规格书报告需要评审；推荐仍保留缺少规格书记录，只是不覆盖状态为 `missing` 如果已有文件下载成功。
10. `result.message` 建议包含类别数量，例如：

    ```text
    已保存 PDF 5 份（规格书 1 / 认证资料 4）
    ```

    避免只写泛化的“已保存 PDF”。

### 5.4 命名冲突与路径安全

必须使用现有 `safe_filename`：

- 去掉 `/ \ : * ? " < > |` 等非法字符。
- 限制文件名长度，避免 Windows 路径过长。
- 文件名冲突时追加序号，不能覆盖已有文件。
- `fileName` 可能带扩展名且大小写不同，需要统一去掉末尾 `.pdf` / `.PDF` 再重建后缀。
- 不要把 `category` 直接拼成未校验的目录名，使用固定映射目录。

### 5.5 日志与诊断

遵循现有日志脱敏约定，不记录 PDF 内容、完整 URL、完整本地路径。

现有事件：

- `download.pdf_missing`
- `download.pdf_saved`
- `download.pdf_failed`
- `download.pdf_retry`
- `download.pdf_report_written`

建议：

- 在 `download.download` 开始记录一次汇总：

  ```text
  download.pdf_attachments
  part=safe_part(part)
  scope=pdf_scope
  datasheet=1
  certification=4
  reference=10
  industry=0
  ```

- `download.pdf_saved` 增加字段：

  ```text
  category=datasheet|certification|reference|industry
  bytes=len(payload)
  ```

  不记录完整文件名；如需区分文件，最多记录处理序号 `index`。

- `download.pdf_failed` 继续记录 `part`、`format=PDF`、`stage`，可增加 `category`。
- `download.pdf_missing` 仍只表示缺少规格书。
- 更新 `docs/fork/日志覆盖审查.md` 与相关日志测试。

### 5.6 预览与界面

本次建议**不修改数据手册预览主链路**：

- 数据手册预览继续读取 `product['datasheets']`（规格书）。
- 商城详情右侧仍只展示规格书预览。
- 如果后续有需求，再在 PDF 预览页增加“资料类型 / 文件”选择器，读取 `product['pdf_attachments']` 并复用 `PdfPreviewWorker` 下载能力。

原因：

- 预览涉及单文件显示、翻页、保存、缓存和大量现有 UI 测试。
- 先实现批量下载的附加资料收益最直接、风险最低。

### 5.7 兼容性与边界情况

必须覆盖：

1. `fileTypeVOList` 不存在 / 非列表：返回空列表，不影响规格书解析。
2. `pdf_property` 为空但有认证资料：默认 `datasheet` 模式仍视为无规格书；`all` 模式可下载认证资料。
3. 重复 URL：只收录一次。
4. 同名不同 URL：保留两份，下载时自动编号，不覆盖。
5. `linkAddress` 为 `null`：正确回退到 `fileUrl`。
6. URL 为相对路径 `/upload/public/pdf/...`：补全 `https://atta.szlcsc.com`。
7. 非 PDF / 损坏 PDF：校验失败，记录错误，不写入输出文件。
8. 国际站回退产品：只有 `datasheets`，`pdf_attachments` 为空，下载行为不变。
9. `pdf_scope` 设置值非法或旧配置缺失：回退 `'datasheet'`。
10. 批处理取消：每个下载循环继续调用 `self.check()`，保留现有取消与事务回滚语义。

---

## 6. 建议实施顺序

1. `store.py`
   - 新增常量映射、URL 解析辅助函数、`pdf_attachments(data)`。
   - `product_page()` 增加 `product['pdf_attachments']`。
   - 保持 `datasheet_urls()` 返回值不变。
2. `pdf_download.py`
   - `DatasheetBatch.download(..., scope='datasheet')` 或新增可选参数。
   - 分类选择、分类目录、文件名冲突处理、汇总日志。
3. `backend.py`
   - `Options` 增加 `pdf_scope`，默认 `'datasheet'`。
   - 调用 `DatasheetBatch.download` 时传入 `options.pdf_scope`。
4. `main.py`
   - 增加 PDF 资料范围下拉框、保存 / 恢复设置、`export_options()` 传参。
5. 测试
   - 新增 / 更新单元测试与 UI 测试。
6. 文档
   - 更新 `app/README.md`、`docs/releases/vX.Y.Z.md`、`docs/fork/日志覆盖审查.md`、`docs/fork/验证记录.md`。
7. 构建与交付
   - 按仓库约定运行回归测试并重建 `outputs/LC-Lib.Conversion.Tools.exe` 与目录版，验证 bundle。

---

## 7. 测试清单

### 7.1 数据层测试

在 `test_store_network.py` 或新建 `test_pdf_attachments.py`：

- 解析包含全部四个分组的商品页 fixture。
- 仅保留白名单 `fileType`，未知类型忽略。
- `linkAddress` 优先于 `fileUrl`。
- `/upload/public/pdf/` 相对路径补全。
- 重复 URL 去重。
- 同名不同 URL 均保留。
- 缺失字段 / 异常数据类型不抛异常。
- 现有 `datasheet_urls()` 仍只返回 `pdf_property`。

### 7.2 下载逻辑测试

在 `test_pdf_download.py`：

- 默认 `pdf_scope='datasheet'` 时只下载规格书，结果与现有测试一致。
- `datasheet_certification` 下载规格书 + 认证资料，保存到各自目录。
- `all` 额外包含参考设计、行业信息。
- 同名文件自动追加序号。
- 单文件下载失败时其余文件继续，状态为部分完成 / 失败符合现有约定。
- 非 PDF 响应被 `validate_pdf()` 拒绝。
- 缺少规格书报告行为不变。
- 取消时停止剩余文件，不写入未完成文件。

### 7.3 设置与 UI 测试

在 `test_settings.py` / `test_pdf_ui.py`：

- 下拉框默认“仅规格书”。
- 保存后重新加载恢复值。
- 非法配置值回退默认。
- `export_options()` 正确传入 `pdf_scope`。
- PDF 未勾选时下拉框禁用或隐藏。

### 7.4 日志测试

- `test_logging_diagnostics.py` 或 `test_pdf_download.py`：
  - 写入 `download.pdf_attachments` 汇总字段。
  - 不包含完整 URL、PDF 内容、本地路径。
  - 隔离 `LOCALAPPDATA` 下日志打包、清除后继续写入和崩溃捕捉不回归。

---

## 8. 验收标准

- [ ] 默认仍只下载规格书，现有用户无感知变化。
- [ ] 可在界面选择“规格书 + 认证资料”或“全部 PDF 资料”。
- [ ] 设置保存后重启仍生效。
- [ ] 规格书仍保存为原路径 `PDF/{part}_{title}.pdf`。
- [ ] 认证资料 / 参考设计 / 行业信息分别保存到清晰子目录。
- [ ] 重复 URL 不重复下载，同名文件不覆盖。
- [ ] 单个附件失败不会中断其他附件，并显示正确结果状态。
- [ ] 日志记录分类数量与失败阶段，不泄露文件内容或完整路径。
- [ ] 不新增 `/datasheet/...` 页面请求。
- [ ] 相关回归测试通过，`verify_bundle.py` 验证通过并更新交付物。

---

## 9. 风险提示

1. **商城页面字段可能变化**：`fileTypeVOList` / `fileType` 是网页内部结构，虽然没有正式 API，但现有规格书解析已依赖同一结构；应继续将解析失败视为无附加资料并保留规格书回退。
2. **证书重复与体积膨胀**：品牌级证书会跨多个物料重复下载；后续可考虑按 URL 跨批次缓存、全局去重或提示用户。
3. **参考设计可能数量较多**：建议设置每类数量 / 大小限制，并默认不下载。
4. **版权与用途**：仅下载商城公开提供的 PDF 原文件，不解析、不修改、不二次分发第三方文档内容。
5. **版本号与发布**：若按仓库流程发版，需要同步更新 `app/lcsc3d/ui/main.py` 的 `VERSION`、`app/version_info.txt`、`.github/workflows/prepare-release.yml` 默认标签、`docs/releases/vX.Y.Z.md` 和 `docs/fork/*` 记录。

---

## 10. 在新电脑上开始执行

```powershell
git pull origin main
git log -1 --oneline
# 确认基线为 3c1c18e 或更新提交
```

然后按第 6 节顺序修改，优先从 `store.py` 的数据解析和对应测试开始，先保证默认行为测试全绿，再接下载范围与 UI。
