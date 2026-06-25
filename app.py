
import re
from io import BytesIO
from collections import Counter
from datetime import date
import pandas as pd
import requests
import streamlit as st
from pypdf import PdfReader
import pdfplumber

BASE = "https://loto.mk"
HEADERS = {"User-Agent": "Mozilla/5.0"}
st.set_page_config(page_title="Лото 7/37 Анализатор v5", layout="wide")

def zone(n):
    if n <= 9: return 1
    if n <= 18: return 2
    if n <= 27: return 3
    return 4

def zone_pattern(nums):
    z=[0,0,0,0]
    for n in nums:
        z[zone(int(n))-1]+=1
    return "-".join(map(str,z))

def adjacent_pairs(nums):
    s=sorted(map(int, nums))
    return sum(1 for a,b in zip(s,s[1:]) if b-a==1)

def valid_group(g):
    return len(g)==7 and len(set(g))==7 and all(1 <= int(n) <= 37 for n in g)

def candidate_pdf_urls(year, kolo):
    names = [
        f"izvestaj_{kolo}_kolo_{year}_Loto7_i_Joker.pdf",
        f"Izvestaj_{kolo}_kolo_{year}_Loto7_i_Joker.pdf",
        f"izvestaj_{kolo}_kolo_{year}_Loto7_Joker.pdf",
        f"izvestaj_{kolo}_kolo_{year}_Loto_7_i_Joker.pdf",
        f"izvestaj_{kolo}_kolo_{year}_Loto7_i_Dzoker.pdf",
        f"izvestaj_{kolo}_kolo_{year}_Loto7_i_Djoker.pdf",
    ]
    folders = ["/DLSFiles/Dokumenti/IZVESTAJI/","/DLSFiles/Dokumenti/Izvestaji/","/DLSFiles/Dokumenti/izvestaji/"]
    return [BASE + folder + name for folder in folders for name in names]

@st.cache_data(show_spinner=False)
def download_pdf(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=25)
        if r.status_code == 200 and r.content[:4] == b"%PDF":
            return r.content
    except Exception:
        return None
    return None

def find_pdf_for_draw(year,kolo):
    for url in candidate_pdf_urls(year,kolo):
        content=download_pdf(url)
        if content:
            return url, content
    return None, None

def extract_text_pypdf(content):
    try:
        reader=PdfReader(BytesIO(content))
        return "\n".join([(p.extract_text() or "") for p in reader.pages])
    except Exception:
        return ""

def extract_by_text_keyword(content):
    text = extract_text_pypdf(content)
    text2 = re.sub(r"7\s*/\s*37", " ", text)
    lines=[re.sub(r"\s+"," ",x).strip() for x in text2.splitlines() if x.strip()]
    candidates=[]
    for i,line in enumerate(lines):
        low=line.lower()
        if "добит" in low or "комбина" in low:
            context=" ".join(lines[i:i+5])
            nums=[int(x) for x in re.findall(r"\b(?:[1-9]|[12][0-9]|3[0-7])\b", context)]
            for start in range(0, len(nums)-6):
                g=nums[start:start+7]
                if valid_group(g):
                    candidates.append(sorted(g))
    return candidates[-1] if candidates else None

def extract_by_visual_lines(content):
    candidates=[]
    try:
        with pdfplumber.open(BytesIO(content)) as pdf:
            for page_no, page in enumerate(pdf.pages[:2]):
                words = page.extract_words(x_tolerance=2, y_tolerance=3, keep_blank_chars=False) or []
                items=[]
                for w in words:
                    txt=str(w.get("text","")).strip()
                    clean=re.sub(r"^[^\d]+|[^\d]+$", "", txt)
                    if re.fullmatch(r"(?:[1-9]|[12][0-9]|3[0-7])", clean):
                        items.append({"n":int(clean),"x0":float(w["x0"]),"x1":float(w["x1"]),"top":float(w["top"])})
                lines=[]
                for it in sorted(items, key=lambda x:(x["top"],x["x0"])):
                    placed=False
                    for line in lines:
                        if abs(line["top_avg"]-it["top"]) <= 6:
                            line["items"].append(it)
                            line["top_avg"]=sum(x["top"] for x in line["items"])/len(line["items"])
                            placed=True
                            break
                    if not placed:
                        lines.append({"top_avg":it["top"],"items":[it]})
                for line in lines:
                    arr=sorted(line["items"], key=lambda x:x["x0"])
                    nums=[x["n"] for x in arr]
                    if len(nums)<7: continue
                    for i in range(len(nums)-6):
                        win=arr[i:i+7]
                        g=[x["n"] for x in win]
                        if not valid_group(g): continue
                        y=sum(x["top"] for x in win)/7
                        nearby=[]
                        for w in words:
                            try:
                                if abs(float(w["top"])-y)<45:
                                    nearby.append(str(w.get("text","")))
                            except Exception:
                                pass
                        nearby_text=" ".join(nearby).lower()
                        xspan=win[-1]["x1"]-win[0]["x0"]
                        score=0
                        for kw in ["добит","комбина","лото","loto","7/37"]:
                            if kw in nearby_text: score += 30
                        if len(nums)==7: score += 30
                        if 80 <= xspan <= 520: score += 10
                        if 55 <= sum(g) <= 210: score += 5
                        for bad in ["фонд","добивки","joker","џокер","исплат","премија","данок"]:
                            if bad in nearby_text: score -= 25
                        candidates.append({"score":score,"nums":sorted(g),"raw":g,"page":page_no+1,"y":round(y,1),"nearby":nearby_text[:160]})
    except Exception:
        return None, candidates
    if not candidates: return None, candidates
    candidates=sorted(candidates, key=lambda c:c["score"], reverse=True)
    return candidates[0]["nums"], candidates[:8]

def choose_final(visual, text):
    if visual and text and visual == text:
        return visual, "ВЕРИФИЦИРАНО", "visual=text"
    if visual and text and visual != text:
        return visual, "СОМНИТЕЛНО", f"visual {visual} != text {text}"
    if visual and not text:
        return visual, "НЕВЕРИФИЦИРАНО", "само visual"
    if text and not visual:
        return text, "НЕВЕРИФИЦИРАНО", "само text"
    return None, "НЕПРОЧИТАНО", "нема резултат"

def add_analysis(df):
    nums_cols=[f"Б{i}" for i in range(1,8)]
    df=df.copy()
    for c in nums_cols: df[c]=df[c].astype(int)
    sorted_nums=df[nums_cols].apply(lambda r: sorted([int(x) for x in r]), axis=1)
    for i in range(7): df[f"Б{i+1}"]=sorted_nums.apply(lambda x:x[i])
    df["Броеви"]=df[nums_cols].astype(str).agg(", ".join, axis=1)
    df["Зонски распоред"]=df[nums_cols].apply(lambda r: zone_pattern(list(r)), axis=1)
    df["Сума"]=df[nums_cols].sum(axis=1)
    df["Парни"]=df[nums_cols].apply(lambda r: sum(int(x)%2==0 for x in r), axis=1)
    df["Непарни"]=7-df["Парни"]
    df["Соседни парови"]=df[nums_cols].apply(lambda r: adjacent_pairs(list(r)), axis=1)
    return df

def build_db(year_from, year_to, max_kolo, debug=False):
    rows=[]; failed=[]; debug_rows=[]
    total=(year_to-year_from+1)*max_kolo
    done=0
    prog=st.progress(0); status=st.empty()
    for year in range(year_from, year_to+1):
        missing=0
        for kolo in range(1, max_kolo+1):
            done += 1
            prog.progress(min(done/total,1.0))
            status.text(f"Проверувам {year}, коло {kolo}...")
            url, content=find_pdf_for_draw(year,kolo)
            if not content:
                missing += 1
                if year==year_to and missing>=10 and kolo>20: break
                continue
            missing=0
            try:
                visual, vcands = extract_by_visual_lines(content)
                text = extract_by_text_keyword(content)
                nums, stt, note = choose_final(visual, text)
                if nums and valid_group(nums):
                    rows.append({"Година":year,"Коло":kolo,
                        "Б1":nums[0],"Б2":nums[1],"Б3":nums[2],"Б4":nums[3],"Б5":nums[4],"Б6":nums[5],"Б7":nums[6],
                        "Визуелно":",".join(map(str,visual)) if visual else "",
                        "Текст":",".join(map(str,text)) if text else "",
                        "Статус":stt,"Белешка":note,"PDF":url})
                    if debug and vcands:
                        for cand in vcands[:3]:
                            debug_rows.append({"Година":year,"Коло":kolo,"Кандидат":cand.get("raw"),"Скор":cand.get("score"),"Y":cand.get("y"),"Околен текст":cand.get("nearby")})
                else:
                    failed.append({"Година":year,"Коло":kolo,"Статус":stt,"Белешка":note,"PDF":url})
            except Exception as e:
                failed.append({"Година":year,"Коло":kolo,"Статус":"ГРЕШКА","Белешка":str(e),"PDF":url})
    prog.empty(); status.empty()
    df=pd.DataFrame(rows)
    if df.empty: return df, pd.DataFrame(failed), pd.DataFrame(debug_rows)
    df=df.drop_duplicates(["Година","Коло"], keep="last")
    df=add_analysis(df).sort_values(["Година","Коло"]).reset_index(drop=True)
    return df, pd.DataFrame(failed), pd.DataFrame(debug_rows)

def frequency_table(df):
    nums_cols=[f"Б{i}" for i in range(1,8)]
    all_nums=[]
    for c in nums_cols: all_nums += df[c].astype(int).tolist()
    cnt=Counter(all_nums)
    return pd.DataFrame({"Број":range(1,38),"Појавувања":[cnt.get(i,0) for i in range(1,38)]})

def sanity_report(df):
    freq=frequency_table(df); n=len(df); warnings=[]
    if n:
        hi=freq[freq["Појавувања"]>n*0.40]
        lo=freq[freq["Појавувања"]<n*0.10]
        if not hi.empty: warnings.append("Сомнително висока фреквенција: "+", ".join([f"{int(r.Број)}={int(r.Појавувања)}" for _,r in hi.iterrows()]))
        if not lo.empty: warnings.append("Сомнително ниска фреквенција: "+", ".join([f"{int(r.Број)}={int(r.Појавувања)}" for _,r in lo.iterrows()]))
    return warnings

def delay_table(df):
    nums_cols=[f"Б{i}" for i in range(1,8)]
    d=df.sort_values(["Година","Коло"]).reset_index(drop=True)
    last={}
    for idx,row in d.iterrows():
        for c in nums_cols: last[int(row[c])] = idx
    n=len(d)
    return pd.DataFrame({"Број":range(1,38),"Доцнење_кола":[n-1-last.get(i,-1) for i in range(1,38)]}).sort_values("Доцнење_кола", ascending=False)

def generate_by_patterns(patterns):
    import random
    zones={1:list(range(1,10)),2:list(range(10,19)),3:list(range(19,28)),4:list(range(28,38))}
    out=[]
    for p in patterns:
        counts=[int(x) for x in p.split("-")]
        nums=[]
        for zi,c in enumerate(counts,1): nums += random.sample(zones[zi], c)
        out.append({"Распоред":p,"Комбинација":" – ".join(map(str,sorted(nums)))})
    return pd.DataFrame(out)

st.title("Лото 7/37 Анализатор v5 - верификација")
st.caption("Визуелно + текстуално читање. Ако се исти → ВЕРИФИЦИРАНО. Ако не → СОМНИТЕЛНО.")

with st.sidebar:
    cy=date.today().year
    year_from=st.number_input("Од година", 2019, cy, 2019)
    year_to=st.number_input("До година", 2019, cy, cy)
    max_kolo=st.number_input("Макс. кола по година", 50, 120, 105)
    debug=st.checkbox("Debug кандидати", value=False)
    run=st.button("Освежи / преземи")

if not run:
    st.info("Притисни „Освежи / преземи“.")
    st.stop()

df, failed_df, debug_df=build_db(int(year_from), int(year_to), int(max_kolo), debug=debug)
if df.empty:
    st.error("Не се доби валидна база.")
    if not failed_df.empty: st.dataframe(failed_df, use_container_width=True)
    st.stop()

warnings=sanity_report(df)
if warnings:
    for w in warnings: st.error(w)
else:
    st.success("Sanity check: нема нереално висока/ниска фреквенција.")

st.success(f"Валидни кола: {len(df)}")

st.subheader("Статус на верификација")
st.dataframe(df["Статус"].value_counts().reset_index().rename(columns={"index":"Статус","Статус":"Пати"}), use_container_width=True)
suspicious=df[df["Статус"]!="ВЕРИФИЦИРАНО"]
if not suspicious.empty:
    st.warning(f"Има {len(suspicious)} кола што не се целосно верифицирани.")
    with st.expander("Провери сомнителни кола"):
        st.dataframe(suspicious[["Година","Коло","Броеви","Визуелно","Текст","Статус","Белешка","PDF"]], use_container_width=True)

c1,c2,c3,c4=st.columns(4)
c1.metric("Кола", len(df))
c2.metric("Различни распореди", df["Зонски распоред"].nunique())
c3.metric("Просечна сума", round(float(df["Сума"].mean()),2))
c4.metric("Прос. соседни парови", round(float(df["Соседни парови"].mean()),2))

st.subheader("База")
st.dataframe(df, use_container_width=True)
st.download_button("Симни CSV со верификација", df.to_csv(index=False).encode("utf-8-sig"), "loto_737_baza_v5_verified.csv", "text/csv")

if not failed_df.empty:
    with st.expander(f"Непрочитани PDF-и: {len(failed_df)}"):
        st.dataframe(failed_df, use_container_width=True)

if not debug_df.empty:
    with st.expander("Debug кандидати"):
        st.dataframe(debug_df, use_container_width=True)

st.subheader("Фреквенција")
freq=frequency_table(df)
st.dataframe(freq.sort_values(["Појавувања","Број"], ascending=[False,True]), use_container_width=True)

st.subheader("Доцнење")
st.dataframe(delay_table(df), use_container_width=True)

st.subheader("Зонски распореди")
patterns=df["Зонски распоред"].value_counts().reset_index()
patterns.columns=["Распоред","Пати"]
st.dataframe(patterns, use_container_width=True)

st.subheader("Генератор")
top=patterns["Распоред"].head(7).tolist()
st.write("Според најчести распореди:")
st.dataframe(generate_by_patterns(top), use_container_width=True)
manual=st.text_input("Рачни распореди", "1-2-2-2,2-2-1-2,2-1-2-2,1-1-2-3,3-2-1-1")
manual_patterns=[x.strip() for x in manual.split(",") if re.match(r"^\d-\d-\d-\d$", x.strip()) and sum(map(int,x.strip().split("-")))==7]
if st.button("Генерирај рачно"):
    st.dataframe(generate_by_patterns(manual_patterns), use_container_width=True)
