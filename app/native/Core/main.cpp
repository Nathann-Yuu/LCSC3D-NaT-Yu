// LCSC3D deterministic native core. JSON lines on stdin/stdout (or --request).
// Currently exposes the footprint geometry / IPC-7351 checker so the Python UI
// and other front ends can share one native implementation.
#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>

using namespace std;

// ---------------------------------------------------------------- minimal JSON
struct Json {
    enum Type { NUL, BOOL, NUM, STR, ARR, OBJ } type = NUL;
    bool boolean = false;
    double number = 0;
    string str;
    vector<Json> arr;
    map<string, Json> obj;

    bool isObj() const { return type == OBJ; }
    bool isArr() const { return type == ARR; }
    bool isStr() const { return type == STR; }
    bool isNum() const { return type == NUM; }
    const Json *get(const string &key) const {
        if (type != OBJ) return nullptr;
        auto it = obj.find(key);
        return it == obj.end() ? nullptr : &it->second;
    }
    string getStr(const string &key, const string &fallback = "") const {
        const Json *v = get(key);
        return v && v->type == STR ? v->str : fallback;
    }
    double getNum(const string &key, double fallback = 0) const {
        const Json *v = get(key);
        return v && v->type == NUM ? v->number : fallback;
    }
    bool getBool(const string &key, bool fallback = false) const {
        const Json *v = get(key);
        return v && v->type == BOOL ? v->boolean : fallback;
    }
};

struct JsonParser {
    const string &text;
    size_t pos = 0;
    string error;
    explicit JsonParser(const string &value) : text(value) {}
    void skip() {
        while (pos < text.size() && (text[pos] == ' ' || text[pos] == '\t' || text[pos] == '\n' || text[pos] == '\r'))
            pos++;
    }
    bool parse(Json &out) {
        skip();
        if (!parseValue(out)) return false;
        skip();
        if (pos != text.size()) {
            error = "trailing content";
            return false;
        }
        return true;
    }
    static void appendUtf8(string &out, unsigned cp) {
        if (cp <= 0x7f) out.push_back((char)cp);
        else if (cp <= 0x7ff) {
            out.push_back((char)(0xc0 | (cp >> 6)));
            out.push_back((char)(0x80 | (cp & 0x3f)));
        } else if (cp <= 0xffff) {
            out.push_back((char)(0xe0 | (cp >> 12)));
            out.push_back((char)(0x80 | ((cp >> 6) & 0x3f)));
            out.push_back((char)(0x80 | (cp & 0x3f)));
        } else {
            out.push_back((char)(0xf0 | (cp >> 18)));
            out.push_back((char)(0x80 | ((cp >> 12) & 0x3f)));
            out.push_back((char)(0x80 | ((cp >> 6) & 0x3f)));
            out.push_back((char)(0x80 | (cp & 0x3f)));
        }
    }
    bool parseValue(Json &out) {
        skip();
        if (pos >= text.size()) { error = "unexpected end"; return false; }
        char c = text[pos];
        if (c == '{') return parseObject(out);
        if (c == '[') return parseArray(out);
        if (c == '"') { out.type = Json::STR; return parseString(out.str); }
        if (c == 't' && text.compare(pos, 4, "true") == 0) { pos += 4; out.type = Json::BOOL; out.boolean = true; return true; }
        if (c == 'f' && text.compare(pos, 5, "false") == 0) { pos += 5; out.type = Json::BOOL; out.boolean = false; return true; }
        if (c == 'n' && text.compare(pos, 4, "null") == 0) { pos += 4; out.type = Json::NUL; return true; }
        if (c == '-' || (c >= '0' && c <= '9')) return parseNumber(out);
        error = "unexpected character";
        return false;
    }
    bool parseNumber(Json &out) {
        char *end = nullptr;
        const char *start = text.c_str() + pos;
        double value = strtod(start, &end);
        if (end == start) { error = "invalid number"; return false; }
        pos = (size_t)(end - text.c_str());
        out.type = Json::NUM;
        out.number = value;
        return true;
    }
    bool parseString(string &out) {
        if (pos >= text.size() || text[pos] != '"') return false;
        pos++;
        out.clear();
        while (pos < text.size()) {
            char c = text[pos++];
            if (c == '"') return true;
            if (c != '\\') { out.push_back(c); continue; }
            if (pos >= text.size()) { error = "bad escape"; return false; }
            char e = text[pos++];
            switch (e) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'b': out.push_back('\b'); break;
                case 'f': out.push_back('\f'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u': {
                    if (pos + 4 > text.size()) { error = "bad unicode escape"; return false; }
                    unsigned cp = 0;
                    for (int i = 0; i < 4; i++) {
                        char h = text[pos++];
                        cp <<= 4;
                        if (h >= '0' && h <= '9') cp |= (unsigned)(h - '0');
                        else if (h >= 'a' && h <= 'f') cp |= (unsigned)(h - 'a' + 10);
                        else if (h >= 'A' && h <= 'F') cp |= (unsigned)(h - 'A' + 10);
                        else { error = "bad unicode escape"; return false; }
                    }
                    if (cp >= 0xd800 && cp <= 0xdbff && pos + 6 <= text.size() && text[pos] == '\\' && text[pos + 1] == 'u') {
                        unsigned low = 0;
                        size_t save = pos;
                        pos += 2;
                        bool ok = true;
                        for (int i = 0; i < 4; i++) {
                            char h = text[pos++];
                            low <<= 4;
                            if (h >= '0' && h <= '9') low |= (unsigned)(h - '0');
                            else if (h >= 'a' && h <= 'f') low |= (unsigned)(h - 'a' + 10);
                            else if (h >= 'A' && h <= 'F') low |= (unsigned)(h - 'A' + 10);
                            else { ok = false; break; }
                        }
                        if (ok && low >= 0xdc00 && low <= 0xdfff) cp = 0x10000 + ((cp - 0xd800) << 10) + (low - 0xdc00);
                        else pos = save;
                    }
                    appendUtf8(out, cp);
                    break;
                }
                default: error = "bad escape"; return false;
            }
        }
        error = "unterminated string";
        return false;
    }
    bool parseArray(Json &out) {
        out.type = Json::ARR;
        pos++;
        skip();
        if (pos < text.size() && text[pos] == ']') { pos++; return true; }
        while (true) {
            Json item;
            if (!parseValue(item)) return false;
            out.arr.push_back(std::move(item));
            skip();
            if (pos >= text.size()) { error = "unterminated array"; return false; }
            if (text[pos] == ',') { pos++; continue; }
            if (text[pos] == ']') { pos++; return true; }
            error = "expected , or ]";
            return false;
        }
    }
    bool parseObject(Json &out) {
        out.type = Json::OBJ;
        pos++;
        skip();
        if (pos < text.size() && text[pos] == '}') { pos++; return true; }
        while (true) {
            skip();
            string key;
            if (!parseString(key)) return false;
            skip();
            if (pos >= text.size() || text[pos] != ':') { error = "expected :"; return false; }
            pos++;
            Json value;
            if (!parseValue(value)) return false;
            out.obj[key] = std::move(value);
            skip();
            if (pos >= text.size()) { error = "unterminated object"; return false; }
            if (text[pos] == ',') { pos++; continue; }
            if (text[pos] == '}') { pos++; return true; }
            error = "expected , or }";
            return false;
        }
    }
};

static string escapeJson(const string &value) {
    string out = "\"";
    for (unsigned char c : value) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    snprintf(buf, sizeof(buf), "\\u%04x", (unsigned)c);
                    out += buf;
                } else out.push_back((char)c);
        }
    }
    out.push_back('"');
    return out;
}

static string formatNumber(double value) {
    if (!std::isfinite(value)) return "null";
    if (value == 0) return "0";
    double truncated = std::trunc(value);
    if (truncated == value && std::fabs(value) < 1e15) {
        char buf[32];
        snprintf(buf, sizeof(buf), "%lld", (long long)value);
        return buf;
    }
    char buf[64];
    snprintf(buf, sizeof(buf), "%.17g", value);
    return buf;
}

static void writeJson(const Json &value, string &out) {
    switch (value.type) {
        case Json::NUL: out += "null"; break;
        case Json::BOOL: out += value.boolean ? "true" : "false"; break;
        case Json::NUM: out += formatNumber(value.number); break;
        case Json::STR: out += escapeJson(value.str); break;
        case Json::ARR: {
            out.push_back('[');
            for (size_t i = 0; i < value.arr.size(); i++) {
                if (i) out.push_back(',');
                writeJson(value.arr[i], out);
            }
            out.push_back(']');
            break;
        }
        case Json::OBJ: {
            out.push_back('{');
            bool first = true;
            for (const auto &entry : value.obj) {
                if (!first) out.push_back(',');
                first = false;
                out += escapeJson(entry.first);
                out.push_back(':');
                writeJson(entry.second, out);
            }
            out.push_back('}');
            break;
        }
    }
}

static Json jsonNull() { return Json(); }
static Json jsonBool(bool v) { Json j; j.type = Json::BOOL; j.boolean = v; return j; }
static Json jsonNum(double v) { Json j; j.type = Json::NUM; j.number = v; return j; }
static Json jsonStr(const string &v) { Json j; j.type = Json::STR; j.str = v; return j; }
static Json jsonArr() { Json j; j.type = Json::ARR; return j; }
static Json jsonObj() { Json j; j.type = Json::OBJ; return j; }

// ------------------------------------------------------------ footprint model
struct PadData {
    string number, shape, layer;
    double ccx = 0, ccy = 0, sx = 0, sy = 0, rotation = 0, drill = 0, slot = 0;
    bool mechanical = false;
    vector<pair<double, double>> vertices;
};

struct PadPolygon {
    vector<pair<double, double>> points;
};

static string trimCopy(const string &value) {
    size_t a = 0, b = value.size();
    while (a < b && std::isspace((unsigned char)value[a])) a++;
    while (b > a && std::isspace((unsigned char)value[b - 1])) b--;
    return value.substr(a, b - a);
}

static string lowerCopy(string value) {
    for (char &c : value) c = (char)std::tolower((unsigned char)c);
    return value;
}

static PadPolygon padPolygon(const PadData &pad) {
    PadPolygon result;
    if (pad.vertices.size() >= 3) {
        result.points = pad.vertices;
        return result;
    }
    double cx = pad.ccx, cy = pad.ccy;
    double halfX = std::fabs(pad.sx) / 2.0, halfY = std::fabs(pad.sy) / 2.0;
    if (pad.shape == "circle") {
        double radius = min(halfX, halfY);
        if (radius > 0) {
            const double pi = 3.14159265358979323846;
            for (int angle = 0; angle < 360; angle += 30) {
                double rad = angle * pi / 180.0;
                result.points.push_back({cx + radius * std::cos(rad), cy + radius * std::sin(rad)});
            }
            return result;
        }
    }
    const double pi = 3.14159265358979323846;
    double angle = pad.rotation * pi / 180.0;
    double cosA = std::cos(angle), sinA = std::sin(angle);
    const double corners[4][2] = {{-halfX, -halfY}, {halfX, -halfY}, {halfX, halfY}, {-halfX, halfY}};
    for (const auto &corner : corners) {
        double x = corner[0], y = corner[1];
        result.points.push_back({cx + x * cosA - y * sinA, cy + x * sinA + y * cosA});
    }
    return result;
}

struct Bounds { double minX, minY, maxX, maxY; };

static Bounds polygonBounds(const vector<pair<double, double>> &points) {
    Bounds b{points[0].first, points[0].second, points[0].first, points[0].second};
    for (const auto &p : points) {
        b.minX = min(b.minX, p.first);
        b.minY = min(b.minY, p.second);
        b.maxX = max(b.maxX, p.first);
        b.maxY = max(b.maxY, p.second);
    }
    return b;
}

static double overlapDepth(const vector<pair<double, double>> &first, const vector<pair<double, double>> &second) {
    bool hasDepth = false;
    double depth = 0;
    const vector<pair<double, double>> *polygons[2] = {&first, &second};
    for (const auto *poly : polygons) {
        size_t n = poly->size();
        for (size_t i = 0; i < n; i++) {
            const auto &a = (*poly)[i];
            const auto &b = (*poly)[(i + 1) % n];
            double axisX = -(b.second - a.second);
            double axisY = b.first - a.first;
            double length = std::sqrt(axisX * axisX + axisY * axisY);
            if (length <= 1e-12) continue;
            axisX /= length;
            axisY /= length;
            double firstMin = 0, firstMax = 0, secondMin = 0, secondMax = 0;
            bool init = true;
            for (const auto &p : first) {
                double v = p.first * axisX + p.second * axisY;
                if (init) { firstMin = firstMax = v; init = false; }
                else { firstMin = min(firstMin, v); firstMax = max(firstMax, v); }
            }
            init = true;
            for (const auto &p : second) {
                double v = p.first * axisX + p.second * axisY;
                if (init) { secondMin = secondMax = v; init = false; }
                else { secondMin = min(secondMin, v); secondMax = max(secondMax, v); }
            }
            double overlap = min(firstMax, secondMax) - max(firstMin, secondMin);
            if (overlap <= 0) return overlap;
            depth = hasDepth ? min(depth, overlap) : overlap;
            hasDepth = true;
        }
    }
    return hasDepth ? depth : 0.0;
}

static int naturalCompare(const string &left, const string &right) {
    size_t i = 0, j = 0;
    while (i < left.size() && j < right.size()) {
        bool di = std::isdigit((unsigned char)left[i]) != 0;
        bool dj = std::isdigit((unsigned char)right[j]) != 0;
        if (di && dj) {
            size_t si = i, sj = j;
            while (i < left.size() && std::isdigit((unsigned char)left[i])) i++;
            while (j < right.size() && std::isdigit((unsigned char)right[j])) j++;
            string ni = left.substr(si, i - si), nj = right.substr(sj, j - sj);
            size_t zi = 0, zj = 0;
            while (zi + 1 < ni.size() && ni[zi] == '0') zi++;
            while (zj + 1 < nj.size() && nj[zj] == '0') zj++;
            string ti = ni.substr(zi), tj = nj.substr(zj);
            if (ti.size() != tj.size()) return ti.size() < tj.size() ? -1 : 1;
            if (ti != tj) return ti < tj ? -1 : 1;
            continue;
        }
        if (left[i] != right[j]) return (unsigned char)left[i] < (unsigned char)right[j] ? -1 : 1;
        i++; j++;
    }
    if (i == left.size() && j == right.size()) return 0;
    return i == left.size() ? -1 : 1;
}

static string naturalPairKey(const string &a, const string &b) {
    return naturalCompare(a, b) <= 0 ? a + "\x1f" + b : b + "\x1f" + a;
}

struct Nominal { const char *metric; double pitch, length, width; };

static const map<string, Nominal> &nominalTable() {
    static const map<string, Nominal> table = {
        {"0201", {"0603", 0.55, 0.35, 0.35}},
        {"0402", {"1005", 1.00, 0.60, 0.65}},
        {"0603", {"1608", 1.65, 0.90, 0.95}},
        {"0805", {"2012", 1.95, 1.025, 1.40}},
        {"1206", {"3216", 3.15, 1.15, 1.80}},
        {"1210", {"3225", 3.15, 1.15, 2.70}},
        {"1812", {"4532", 4.15, 1.15, 3.40}},
        {"2010", {"5025", 4.95, 1.15, 2.70}},
        {"2512", {"6332", 6.35, 1.15, 3.40}},
    };
    return table;
}

static const map<string, string> &metricToImperial() {
    static const map<string, string> table = {
        {"0603", "0201"}, {"1005", "0402"}, {"1608", "0603"}, {"2012", "0805"},
        {"3216", "1206"}, {"3225", "1210"}, {"4532", "1812"}, {"5025", "2010"}, {"6332", "2512"},
    };
    return table;
}

static string findMetricToken(const string &text) {
    for (size_t i = 0; i < text.size(); i++) {
        if (!std::isdigit((unsigned char)text[i])) continue;
        if (i > 0 && std::isdigit((unsigned char)text[i - 1])) continue;
        if (i + 4 > text.size()) continue;
        bool four = true;
        for (size_t k = 0; k < 4; k++) if (!std::isdigit((unsigned char)text[i + k])) { four = false; break; }
        if (!four) continue;
        size_t j = i + 4;
        while (j < text.size() && std::isspace((unsigned char)text[j])) j++;
        if (j + 6 <= text.size() && lowerCopy(text.substr(j, 6)) == "metric")
            return text.substr(i, 4);
    }
    return "";
}

static string findImperialToken(const string &text) {
    static const char *tokens[] = {"0201", "0402", "0603", "0805", "1206", "1210", "1812", "2010", "2512"};
    for (size_t i = 0; i < text.size(); i++) {
        if (i > 0 && std::isdigit((unsigned char)text[i - 1])) continue;
        for (const char *token : tokens) {
            if (text.compare(i, 4, token) == 0) {
                size_t next = i + 4;
                if (next < text.size() && std::isdigit((unsigned char)text[next])) continue;
                return token;
            }
        }
    }
    return "";
}

static string chipSize(const string &effectivePackage, const string &footprintName) {
    const string texts[2] = {effectivePackage, footprintName};
    for (const string &raw : texts) {
        if (raw.empty()) continue;
        string metric = findMetricToken(raw);
        if (!metric.empty()) {
            auto it = metricToImperial().find(metric);
            if (it != metricToImperial().end()) return it->second;
        }
        string imperial = findImperialToken(raw);
        if (!imperial.empty()) return imperial;
    }
    return "";
}

static bool startsWithKeyword(const string &name, size_t pos, const char *keyword) {
    size_t len = strlen(keyword);
    if (pos + len > name.size()) return false;
    for (size_t i = 0; i < len; i++)
        if (std::tolower((unsigned char)name[pos + i]) != std::tolower((unsigned char)keyword[i])) return false;
    return true;
}

static bool isNameSep(char c) { return c == '-' || c == '_' || std::isspace((unsigned char)c); }

static bool chipCandidate(const string &referenceRaw, const string &nameRaw) {
    string reference = trimCopy(referenceRaw);
    while (!reference.empty() && reference.back() == '?') reference.pop_back();
    reference = trimCopy(reference);
    for (char &c : reference) c = (char)std::toupper((unsigned char)c);
    if (reference == "R" || reference == "C" || reference == "L") return true;
    string name = trimCopy(nameRaw);
    const char *keywords[] = {"R", "C", "L", "RES", "CAP", "IND"};
    for (const char *keyword : keywords) {
        if (!startsWithKeyword(name, 0, keyword)) continue;
        size_t after = strlen(keyword);
        if (after < name.size() && isNameSep(name[after])) after++;
        if (after < name.size() && std::isdigit((unsigned char)name[after])) return true;
    }
    const char *inner[] = {"RES", "CAP", "IND", "CHIP"};
    for (size_t pos = 0; pos < name.size(); pos++) {
        if (!(pos == 0 || isNameSep(name[pos - 1]))) continue;
        for (const char *keyword : inner) {
            if (!startsWithKeyword(name, pos, keyword)) continue;
            size_t after = pos + strlen(keyword);
            if (after < name.size() && isNameSep(name[after])) return true;
        }
    }
    return false;
}

struct InputComponent {
    string part, packageArg, footprintName;
    bool hasFootprint = false, hasSymbol = false;
    string reference;
    set<string> pinNumbers;
    vector<PadData> pads;
    bool hasSilkscreen = false;
};

struct NativeFinding {
    string severity, code;
    Json params = jsonObj();
};

static NativeFinding makeFinding(const string &severity, const string &code, Json params = jsonObj()) {
    NativeFinding f;
    f.severity = severity;
    f.code = code;
    f.params = std::move(params);
    return f;
}

static InputComponent readInput(const Json &params) {
    InputComponent input;
    input.part = params.getStr("part");
    input.packageArg = params.getStr("package");
    input.footprintName = params.getStr("footprint_name");
    const Json *footprint = params.get("footprint");
    if (footprint && footprint->isObj()) {
        input.hasFootprint = true;
        const Json *items = footprint->get("items");
        if (items && items->isArr()) {
            for (const Json &item : items->arr) {
                if (!item.isObj()) continue;
                string type = item.getStr("type");
                if (type == "pad") {
                    PadData pad;
                    pad.number = item.getStr("number");
                    pad.shape = item.getStr("shape", "rect");
                    pad.layer = item.getStr("layer", "top_copper");
                    pad.ccx = item.getNum("ccx");
                    pad.ccy = item.getNum("ccy");
                    pad.sx = item.getNum("sx");
                    pad.sy = item.getNum("sy");
                    pad.rotation = item.getNum("rotation");
                    pad.drill = item.getNum("drill");
                    pad.slot = item.getNum("slot");
                    pad.mechanical = item.getBool("mechanical");
                    const Json *vertices = item.get("vertices");
                    if (vertices && vertices->isArr()) {
                        for (const Json &v : vertices->arr) {
                            if (v.isObj()) pad.vertices.push_back({v.getNum("x"), v.getNum("y")});
                        }
                    }
                    input.pads.push_back(std::move(pad));
                } else if (type == "graphic") {
                    if (item.getBool("visible") && (item.getStr("layer") == "top_silk" || item.getStr("layer") == "bottom_silk"))
                        input.hasSilkscreen = true;
                }
            }
        }
    }
    const Json *symbol = params.get("symbol");
    if (symbol && symbol->isObj()) {
        input.hasSymbol = true;
        input.reference = symbol->getStr("reference");
        const Json *pins = symbol->get("pins");
        if (pins && pins->isArr()) {
            for (const Json &pin : pins->arr) {
                if (pin.isStr() && !pin.str.empty()) input.pinNumbers.insert(pin.str);
            }
        }
    }
    return input;
}

static Json checkFootprint(const Json &params, string &error) {
    InputComponent input = readInput(params);
    string effectivePackage = input.packageArg.empty() ? input.footprintName : input.packageArg;
    Json result = jsonObj();
    result.obj["part"] = jsonStr(input.part);
    result.obj["package"] = jsonStr(effectivePackage);

    vector<NativeFinding> findings;
    if (!input.hasFootprint) {
        Json missing = jsonObj();
        missing.obj["severity"] = jsonStr("error");
        missing.obj["code"] = jsonStr("footprint_missing");
        missing.obj["params"] = jsonObj();
        Json list = jsonArr();
        list.arr.push_back(missing);
        result.obj["family"] = jsonStr("");
        result.obj["pad_count"] = jsonNum(0);
        result.obj["pin_count"] = jsonNum(0);
        result.obj["ipc"] = jsonNull();
        result.obj["findings"] = list;
        return result;
    }

    vector<PadData> copper;
    for (const PadData &pad : input.pads)
        if (!pad.number.empty() && !pad.mechanical) copper.push_back(pad);

    map<string, vector<size_t>> padNumbers;
    for (size_t i = 0; i < copper.size(); i++) padNumbers[copper[i].number].push_back(i);

    if (copper.empty()) {
        findings.push_back(makeFinding("error", "no_copper_pads"));
    } else if (!input.pinNumbers.empty()) {
        set<string> padKeys;
        for (const auto &entry : padNumbers) padKeys.insert(entry.first);
        vector<string> missing;
        for (const string &pin : input.pinNumbers)
            if (!padKeys.count(pin)) missing.push_back(pin);
        vector<string> extra;
        for (const string &pad : padKeys)
            if (!input.pinNumbers.count(pad)) extra.push_back(pad);
        if (!missing.empty()) {
            Json p = jsonObj();
            Json names = jsonArr();
            for (const string &name : missing) names.arr.push_back(jsonStr(name));
            p.obj["names"] = names;
            findings.push_back(makeFinding("error", "pin_without_pad", p));
        }
        if (!extra.empty()) {
            Json p = jsonObj();
            Json names = jsonArr();
            for (const string &name : extra) names.arr.push_back(jsonStr(name));
            p.obj["names"] = names;
            findings.push_back(makeFinding("warning", "pad_without_pin", p));
        }
    }

    const double MIN_ANNULAR_RING = 0.05;
    for (const PadData &pad : copper) {
        if (pad.vertices.empty() && (pad.sx <= 0 || pad.sy <= 0)) {
            Json p = jsonObj();
            p.obj["number"] = jsonStr(pad.number);
            p.obj["x"] = jsonNum(pad.sx);
            p.obj["y"] = jsonNum(pad.sy);
            findings.push_back(makeFinding("error", "pad_size_invalid", p));
        }
        if (pad.drill > 0) {
            double minDim = min(pad.sx, pad.sy), maxDim = max(pad.sx, pad.sy);
            if (pad.drill >= minDim) {
                Json p = jsonObj();
                p.obj["number"] = jsonStr(pad.number);
                p.obj["drill"] = jsonNum(pad.drill);
                p.obj["min_dim"] = jsonNum(minDim);
                findings.push_back(makeFinding("error", "drill_exceeds_pad", p));
            } else {
                double ring = (minDim - pad.drill) / 2.0;
                if (ring < MIN_ANNULAR_RING - 1e-9) {
                    Json p = jsonObj();
                    p.obj["number"] = jsonStr(pad.number);
                    p.obj["ring"] = jsonNum(ring);
                    p.obj["minimum"] = jsonNum(MIN_ANNULAR_RING);
                    findings.push_back(makeFinding("warning", "annular_ring_small", p));
                }
            }
            if (pad.slot > 0 && pad.slot > maxDim + 1e-9) {
                Json p = jsonObj();
                p.obj["number"] = jsonStr(pad.number);
                p.obj["slot"] = jsonNum(pad.slot);
                p.obj["max_dim"] = jsonNum(maxDim);
                findings.push_back(makeFinding("error", "slot_exceeds_pad", p));
            }
            if (pad.layer == "top_copper" || pad.layer == "bottom_copper") {
                Json p = jsonObj();
                p.obj["number"] = jsonStr(pad.number);
                findings.push_back(makeFinding("warning", "drill_outside_multilayer", p));
            }
        } else if (pad.layer == "all_copper") {
            Json p = jsonObj();
            p.obj["number"] = jsonStr(pad.number);
            findings.push_back(makeFinding("error", "multilayer_pad_without_drill", p));
        }
    }

    const double OVERLAP_TOLERANCE = 0.02;
    const size_t MAX_OVERLAP_PADS = 300;
    vector<PadPolygon> shapes;
    size_t shapeCount = min(copper.size(), MAX_OVERLAP_PADS);
    for (size_t i = 0; i < shapeCount; i++) shapes.push_back(padPolygon(copper[i]));
    if (shapeCount > 0) {
        set<string> reported;
        for (size_t index = 0; index < shapeCount; index++) {
            Bounds firstBounds = polygonBounds(shapes[index].points);
            for (size_t secondIndex = index + 1; secondIndex < shapeCount; secondIndex++) {
                const PadData &a = copper[index], &b = copper[secondIndex];
                if (a.number == b.number) continue;
                string pair = naturalPairKey(a.number, b.number);
                if (reported.count(pair)) continue;
                Bounds secondBounds = polygonBounds(shapes[secondIndex].points);
                if (firstBounds.maxX <= secondBounds.minX + OVERLAP_TOLERANCE
                        || secondBounds.maxX <= firstBounds.minX + OVERLAP_TOLERANCE
                        || firstBounds.maxY <= secondBounds.minY + OVERLAP_TOLERANCE
                        || secondBounds.maxY <= firstBounds.minY + OVERLAP_TOLERANCE) continue;
                double depth = overlapDepth(shapes[index].points, shapes[secondIndex].points);
                if (depth > OVERLAP_TOLERANCE) {
                    reported.insert(pair);
                    Json p = jsonObj();
                    p.obj["a"] = jsonStr(a.number);
                    p.obj["b"] = jsonStr(b.number);
                    p.obj["depth"] = jsonNum(depth);
                    findings.push_back(makeFinding("error", "pad_overlap", p));
                }
            }
        }
        if (copper.size() > MAX_OVERLAP_PADS) {
            Json p = jsonObj();
            p.obj["limit"] = jsonNum((double)MAX_OVERLAP_PADS);
            findings.push_back(makeFinding("info", "overlap_check_skipped", p));
        }
        vector<pair<double, double>> outline;
        for (const PadPolygon &polygon : shapes)
            for (const auto &point : polygon.points) outline.push_back(point);
        Bounds bounds = polygonBounds(outline);
        double spanX = bounds.maxX - bounds.minX, spanY = bounds.maxY - bounds.minY;
        if (max(spanX, spanY) > 150) {
            Json p = jsonObj();
            p.obj["span_x"] = jsonNum(spanX);
            p.obj["span_y"] = jsonNum(spanY);
            findings.push_back(makeFinding("warning", "footprint_extent_large", p));
        } else if (max(spanX, spanY) < 0.2) {
            Json p = jsonObj();
            p.obj["span_x"] = jsonNum(spanX);
            p.obj["span_y"] = jsonNum(spanY);
            findings.push_back(makeFinding("warning", "footprint_extent_small", p));
        }
    }

    if (!input.hasSilkscreen)
        findings.push_back(makeFinding("info", "no_silkscreen"));

    int duplicateGroups = 0;
    for (const auto &entry : padNumbers)
        if (entry.second.size() > 1) duplicateGroups++;
    if (duplicateGroups) {
        Json p = jsonObj();
        p.obj["groups"] = jsonNum(duplicateGroups);
        findings.push_back(makeFinding("info", "duplicate_pad_numbers", p));
    }

    // IPC-7351B nominal comparison for two-terminal chip passives.
    Json ipcResult = jsonNull();
    string family;
    string size = chipSize(effectivePackage, input.footprintName);
    bool candidate = chipCandidate(input.hasSymbol ? input.reference : "", effectivePackage);
    if (!size.empty() && candidate && copper.size() == 2 && copper[0].drill == 0 && copper[1].drill == 0) {
        const PadData &first = copper[0], &second = copper[1];
        if (first.layer == second.layer && (first.layer == "top_copper" || first.layer == "bottom_copper")) {
            PadPolygon poly1 = padPolygon(first), poly2 = padPolygon(second);
            Bounds bounds1 = polygonBounds(poly1.points), bounds2 = polygonBounds(poly2.points);
            double dx = second.ccx - first.ccx, dy = second.ccy - first.ccy;
            bool horizontal = std::fabs(dx) >= std::fabs(dy);
            double pitch = horizontal ? std::fabs(dx) : std::fabs(dy);
            double extent1x = bounds1.maxX - bounds1.minX, extent1y = bounds1.maxY - bounds1.minY;
            double extent2x = bounds2.maxX - bounds2.minX, extent2y = bounds2.maxY - bounds2.minY;
            double length = ((horizontal ? extent1x : extent1y) + (horizontal ? extent2x : extent2y)) / 2.0;
            double width = ((horizontal ? extent1y : extent1x) + (horizontal ? extent2y : extent2x)) / 2.0;
            auto nominalIt = nominalTable().find(size);
            if (nominalIt != nominalTable().end()) {
                const Nominal &nominal = nominalIt->second;
                double measured[3] = {pitch, length, width};
                double nominalValues[3] = {nominal.pitch, nominal.length, nominal.width};
                const char *keys[3] = {"pitch", "length", "width"};
                double worst = 0;
                for (int i = 0; i < 3; i++) {
                    double deviation = (measured[i] - nominalValues[i]) / nominalValues[i];
                    worst = max(worst, std::fabs(deviation));
                }
                const double IPC_WARN = 0.20, IPC_ERROR = 0.40;
                string label = size + "/" + nominal.metric;
                Json ipc = jsonObj();
                ipc.obj["size"] = jsonStr(size);
                Json measuredObj = jsonObj();
                for (int i = 0; i < 3; i++) measuredObj.obj[keys[i]] = jsonNum(measured[i]);
                ipc.obj["measured"] = measuredObj;
                ipc.obj["worst"] = jsonNum(worst);
                ipcResult = ipc;
                family = "chip:" + size;
                auto ipcParams = [&]() {
                    Json p = jsonObj();
                    p.obj["label"] = jsonStr(label);
                    p.obj["worst"] = jsonNum(worst);
                    for (int i = 0; i < 3; i++) {
                        p.obj[keys[i]] = jsonNum(measured[i]);
                        p.obj[string("nominal_") + keys[i]] = jsonNum(nominalValues[i]);
                    }
                    return p;
                };
                if (worst <= IPC_WARN) {
                    findings.push_back(makeFinding("info", "ipc_chip_ok", ipcParams()));
                } else if (worst <= IPC_ERROR) {
                    findings.push_back(makeFinding("warning", "ipc_chip_deviation", ipcParams()));
                } else {
                    findings.push_back(makeFinding("error", "ipc_chip_mismatch", ipcParams()));
                }
            }
        }
    }

    auto severityRank = [](const string &severity) {
        if (severity == "error") return 0;
        if (severity == "warning") return 1;
        if (severity == "info") return 2;
        return 3;
    };
    stable_sort(findings.begin(), findings.end(), [&](const NativeFinding &a, const NativeFinding &b) {
        return severityRank(a.severity) < severityRank(b.severity);
    });
    Json list = jsonArr();
    for (const NativeFinding &finding : findings) {
        Json item = jsonObj();
        item.obj["severity"] = jsonStr(finding.severity);
        item.obj["code"] = jsonStr(finding.code);
        item.obj["params"] = finding.params;
        list.arr.push_back(std::move(item));
    }
    result.obj["family"] = jsonStr(family);
    result.obj["pad_count"] = jsonNum((double)copper.size());
    result.obj["pin_count"] = jsonNum((double)input.pinNumbers.size());
    result.obj["ipc"] = ipcResult;
    result.obj["findings"] = list;
    (void)error;
    return result;
}

// --------------------------------------------------------------------- server
static string handleRequest(const string &line) {
    Json request;
    JsonParser parser(line);
    if (!parser.parse(request) || !request.isObj()) {
        Json response = jsonObj();
        response.obj["id"] = jsonNull();
        response.obj["ok"] = jsonBool(false);
        Json err = jsonObj();
        err.obj["code"] = jsonStr("invalid_json");
        err.obj["message"] = jsonStr(parser.error.empty() ? "invalid request" : parser.error);
        response.obj["error"] = err;
        string out;
        writeJson(response, out);
        return out;
    }
    const Json *id = request.get("id");
    string method = request.getStr("method");
    Json response = jsonObj();
    if (id) response.obj["id"] = *id; else response.obj["id"] = jsonNull();
    Json result, error;
    bool ok = false;
    if (method == "ping" || method == "info") {
        ok = true;
        result = jsonObj();
        result.obj["name"] = jsonStr("lcsc3d-core");
        result.obj["protocol"] = jsonNum(1);
        Json methods = jsonArr();
        methods.arr.push_back(jsonStr("footprint.check"));
        methods.arr.push_back(jsonStr("ping"));
        result.obj["methods"] = methods;
    } else if (method == "footprint.check") {
        const Json *params = request.get("params");
        if (!params || !params->isObj()) {
            error = jsonObj();
            error.obj["code"] = jsonStr("invalid_params");
            error.obj["message"] = jsonStr("params must be an object");
        } else {
            string detail;
            result = checkFootprint(*params, detail);
            ok = true;
        }
    } else {
        error = jsonObj();
        error.obj["code"] = jsonStr("unknown_method");
        error.obj["message"] = jsonStr("unknown method");
    }
    response.obj["ok"] = jsonBool(ok);
    if (ok) response.obj["result"] = result;
    else response.obj["error"] = error;
    string out;
    writeJson(response, out);
    return out;
}

int main(int argc, char **argv) {
    ios::sync_with_stdio(false);
    if (argc >= 2 && string(argv[1]) == "--version") {
        cout << "lcsc3d-core 1.0.0 protocol=1\n";
        return 0;
    }
    if (argc >= 3 && string(argv[1]) == "--request") {
        string line = argv[2];
        string response = handleRequest(line);
        cout << response << "\n";
        return 0;
    }
    string line;
    while (getline(cin, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (trimCopy(line).empty()) continue;
        string response = handleRequest(line);
        cout << response << "\n" << flush;
    }
    return 0;
}