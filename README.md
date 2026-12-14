# Organizator de rețete (`Carte_de_retete`)

Proiect **PCLP 2026–2027** • Cod temă: **P07** • Grupa: **421Bb**

Aplicație completă pentru organizarea și descoperirea rețetelor culinare, personalizată după profilul nutrițional, alergiile și electrocasnicele din bucătăria fiecărui utilizator. Include un catalog de peste **1.145 de rețete**, comunitate de utilizatori, asistent culinar **AI Chef Studio**, mod de gătire pas cu pas cu cronometru, planificator săptămânal, cămară virtuală și listă automată de cumpărături.

---

## Versiunea Web

- **Site aplicație:** [Organizator de rețete Web](https://cartederetete.ai.studio)
- **Bază de date:** Versiunea web utilizează **Firebase** pentru gestionarea datelor aplicației și a conturilor utilizatorilor.

---

## Funcționalități principale

### 1. Catalog culinar extins (1.145+ rețete)
- **20 de rețete de bază** (`recipes_seed.json`) și **1.125 de rețete clasice structurate** (`recipes_jamila_seed.json`) cu ingrediente, cantități și unități clare, temperaturi de gătire, timpi de pregătire/gătire și pași ordonați.
- Căutare rapidă după titlu, ingrediente sau etichete, filtrare după aparatul de bucătărie și timp de preparare, sortare după relevanță/popularitate/timp și paginare **25 de rețete pe pagină**.
- Atribuire discretă a sursei acolo unde rețetele clasice provin dintr-o colecție de inspirație, fără materiale video incluse.

### 2. Profil culinar personalizat & Calculator metabolic (TDEE)
- Chestionar de configurare în **3 pași**:
  1. Parametri fizici, nivel de activitate și obiectiv nutrițional (slăbit, menținere, masă musculară).
  2. Dietă (omnivor, vegetarian, vegan, mediteranean, low-carb), alergii alimentare, ingrediente evitate, timp disponibil și nivel de experiență.
  3. Electrocasnicele disponibile în bucătărie, inclusiv **modelul exact** al acestora (ex. Airfryer, cuptor, multicooker, Thermomix).
- Calcul automat al necesarului zilnic de calorii și macronutrienți (proteine, carbohidrați, grăsimi) și semnalare automată a rețetelor compatibile sau cu alergeni.

### 3. Comunitate & Izolare Public / Privat
- Autentificare securizată cu parole criptate (`bcrypt`) și profiluri personalizabile de utilizator.
- Control strict al vizibilității per rețetă:
  - **Privată / Draft:** vizibilă exclusiv pe contul proprietarului.
  - **Publică:** vizibilă tuturor membrilor în secțiunea **Comunitate**.
- Interacțiuni comunitare: aprecieri (like), favorite, recenzii cu rating 1–5 stele, comentarii și funcție **Remix Chat** pentru a adapta orice rețetă păstrând atribuirea către autorul original.

### 4. AI Chef Studio (Chat-to-Recipe)
- Generare și rafinare conversațională de rețete (modificare număr de porții, înlocuiri de ingrediente, restricții de alergeni, adaptare la un alt aparat).
- Preview live editabil pentru draftul rețetei, vizualizare diferențe (**Diff**) între versiuni și buton **Undo**.
- Suport multimodal (atașare fotografii cu ingrediente) și extragere din linkuri culinare publice, cu verificare automată a temperaturilor și duratelor termice.

### 5. Mod de gătire interactiv
- Ghid pas cu pas cu cronometru integrat pentru fiecare etapă.
- Calibrare automată a temperaturii și a timpului de gătire pentru aparatul și modelul ales din profil, păstrând nemodificați timpii pașilor de pregătire la rece.

### 6. Plan de Mese, Cămară & Listă de cumpărături
- **Plan săptămânal** pe 7 zile (mic dejun, prânz, cină, gustare) cu bare de progres caloric față de ținta zilnică și generare automată compatibilă cu alergiile utilizatorului.
- **Cămară virtuală** cu urmărirea datelor de expirare, procent de potrivire pe rețetele din catalog și recomandări anti-risipă în AI Chef Studio.
- **Listă de cumpărături** consolidată pe categorii direct din planul săptămânal, cu conversie de unități (`kg` -> `g`, `l` -> `ml`), deducere automată a stocului din cămară și export **Markdown**.

### 7. Securitate (`security/`)
- Gestionare separată a cheilor API prin variabile de mediu / `.env` (`security/.env.example`), fără credențiale în codul sursă.
- Guardrails de domeniu culinar, protecție anti-SSRF la validarea URL-urilor externe și izolarea permisiunilor per utilizator.

---

## Structura proiectului

```text
Carte_de_retete/
├── main.py                     # Punctul de intrare și dashboard-ul principal desktop (CustomTkinter)
├── ui_components.py            # Componente UI: profiluri, detalii rețetă, editor, AI Chef Studio
├── database.py                 # Bază de date SQLite (schema v2, autentificare, comunitate, planificare)
├── ai_service.py               # Chat-to-Recipe, calibrare electrocasnice, verifier culinar, extractor linkuri
├── planner.py                  # Planificator săptămânal, cămară virtuală și listă de cumpărături
├── recipes_seed.json           # 20 de rețete inițiale de bază
├── recipes_jamila_seed.json    # 1.125 de rețete clasice structurate
├── security/
│   ├── __init__.py
│   ├── secrets_manager.py      # Încărcare chei API din mediu / .env
│   ├── access_and_guards.py    # Permisiuni, guardrails culinare și validare URL
│   └── .env.example            # Model fișier variabile de mediu
├── requirements.txt            # Dependențe Python
├── Fisa_echipei.pdf            # Fișa echipei și a proiectului (PCLP 2026–2027)
└── README.md
```

---

## Instalare și rulare locală (Aplicația Desktop)

### Cerințe
- Python **3.11** sau mai nou

### Pași de rulare
```bash
git clone https://github.com/RarescC/Carte_de_retete.git
cd Carte_de_retete
pip install -r requirements.txt
python main.py
```

### Configurare opțională pentru funcțiile AI
1. Copiază `security/.env.example` într-un fișier `.env` în rădăcina proiectului (sau în `security/.env`).
2. Adaugă cheia ta în variabila `GEMINI_API_KEY` (fișierele `.env` sunt ignorate automat prin `.gitignore`).
3. Alternativ, cheia poate fi introdusă direct din interfața **AI Chef Studio** la prima utilizare.
