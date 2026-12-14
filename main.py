import json
import queue
import re
import os
import threading
import customtkinter as ctk
from tkinter import filedialog, messagebox
from PIL import Image

from database import (
    register_user,
    authenticate_user,
    save_preferences,
    get_user_by_id,
    get_recipes,
    search_recipes,
    add_custom_recipe,
    delete_private_recipe,
    delete_recipe,
    toggle_favorite,
    toggle_like,
    import_recipes_from_json,
    add_or_update_review,
    get_recipe_reviews,
    get_recipe_rating_stats,
    save_ai_chat_message,
    get_ai_chat_history,
    clear_ai_chat_history,
    get_setting,
    set_setting,
    save_device_session,
    get_user_by_device_session,
    clear_device_session,
    list_pantry_items,
    get_community_facets,
    seed_jamila_catalog,
)
from security import get_device_id, get_device_name
from planner import (
    calculate_tdee_targets,
    compute_pantry_match,
    estimate_recipe_macros,
    score_recipe_for_profile,
)
from ui_components import (
    ChatRecipeWorkspace,
    MealPlannerView,
    PantryAndShoppingView,
    ProfileModal,
    RecipeEditorModal,
    ScheduleRecipeModal,
    open_recipe_detail_modal,
)
from ai_service import (
    ask_chef_ai,
    adapt_recipe_for_appliance,
    adapt_recipe_with_gemini,
    is_thermal_step,
    save_api_credentials,
    get_configured_api_key
)


def paginate_items(items: list, page: int, page_size: int = 25) -> tuple[list, int, int, int]:
    """Slice a list for 1-based pagination -> (page_items, current_page, total_pages, total_count)."""
    total = len(items)
    size = max(1, int(page_size))
    total_pages = max(1, (total + size - 1) // size)
    current = max(1, min(int(page), total_pages))
    start = (current - 1) * size
    return items[start : start + size], current, total_pages, total
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

class StarRatingFrame(ctk.CTkFrame):
    def __init__(self, master, initial_rating=5):
        super().__init__(master, fg_color="transparent")
        self.rating = initial_rating
        self.star_buttons = []

        for i in range(1, 6):
            btn = ctk.CTkButton(
                self,
                text="★",
                width=36,
                height=36,
                fg_color="transparent",
                hover_color=("gray85", "gray25"),
                font=ctk.CTkFont(size=24),
                command=lambda val=i: self.set_rating(val)
            )
            btn.pack(side="left", padx=2)
            self.star_buttons.append(btn)

        self.update_stars()

    def set_rating(self, val):
        self.rating = val
        self.update_stars()

    def update_stars(self):
        for idx, btn in enumerate(self.star_buttons, start=1):
            if idx <= self.rating:
                btn.configure(text="★", text_color="#f1c40f")
            else:
                btn.configure(text="☆", text_color="gray60")

    def get_rating(self):
        return self.rating
class AuthFrame(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.master = master

        self.card = ctk.CTkFrame(self, width=420, corner_radius=16)
        self.card.place(relx=0.5, rely=0.5, anchor="center")

        self.title_label = ctk.CTkLabel(
            self.card,
            text="Organizator de rețete",
            font=ctk.CTkFont(size=26, weight="bold")
        )
        self.title_label.pack(padx=30, pady=(32, 6))

        self.subtitle_label = ctk.CTkLabel(
            self.card,
            text="Etapa 1: Autentificare și Configurare",
            font=ctk.CTkFont(size=13),
            text_color="gray70"
        )
        self.subtitle_label.pack(padx=30, pady=(0, 20))

        self.mode_selector = ctk.CTkSegmentedButton(
            self.card,
            values=["Autentificare", "Înregistrare"],
            command=self.on_mode_change,
            height=36,
            font=ctk.CTkFont(size=14, weight="bold")
        )
        self.mode_selector.set("Autentificare")
        self.mode_selector.pack(padx=30, pady=(0, 20), fill="x")

        self.email_entry = ctk.CTkEntry(
            self.card,
            placeholder_text="Adresă de email",
            height=42,
            font=ctk.CTkFont(size=13)
        )
        self.email_entry.pack(padx=30, pady=(0, 12), fill="x")
        self.email_entry.bind("<Return>", lambda event: self.handle_submit())

        self.password_entry = ctk.CTkEntry(
            self.card,
            placeholder_text="Parolă",
            show="*",
            height=42,
            font=ctk.CTkFont(size=13)
        )
        self.password_entry.pack(padx=30, pady=(0, 12), fill="x")
        self.password_entry.bind("<Return>", lambda event: self.handle_submit())

        self.remember_var = ctk.BooleanVar(value=True)
        self.remember_checkbox = ctk.CTkCheckBox(
            self.card,
            text="Ține-mă minte pe acest laptop",
            variable=self.remember_var,
            font=ctk.CTkFont(size=12),
            checkbox_width=20,
            checkbox_height=20
        )
        self.remember_checkbox.pack(padx=30, pady=(0, 10), anchor="w")

        self.status_label = ctk.CTkLabel(
            self.card,
            text="",
            font=ctk.CTkFont(size=12),
            wraplength=340,
            justify="center"
        )
        self.status_label.pack(padx=30, pady=(0, 12))

        self.submit_btn = ctk.CTkButton(
            self.card,
            text="Conectare",
            height=42,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self.handle_submit
        )
        self.submit_btn.pack(padx=30, pady=(0, 28), fill="x")

    def on_mode_change(self, mode):
        self.status_label.configure(text="")
        if mode == "Autentificare":
            self.submit_btn.configure(text="Conectare")
        else:
            self.submit_btn.configure(text="Creează cont")

    def handle_submit(self):
        email = self.email_entry.get().strip()
        password = self.password_entry.get()

        if not email or not password:
            self.status_label.configure(
                text="Te rugăm să introduci atât adresa de email, cât și parola.",
                text_color="#e74c3c"
            )
            return

        current_mode = self.mode_selector.get()
        if current_mode == "Autentificare":
            user = authenticate_user(email, password)
            if not user:
                self.status_label.configure(
                    text="Email sau parolă incorectă.",
                    text_color="#e74c3c"
                )
                return
            self.status_label.configure(
                text="Autentificare reușită!",
                text_color="#2ecc71"
            )
            if self.remember_var.get():
                save_device_session(get_device_id(), user["id"], get_device_name())
            else:
                clear_device_session(get_device_id())

            if user["onboarding_completed"] == 0:
                self.master.show_questionnaire(user)
            else:
                self.master.show_dashboard(user)
        else:
            success, result = register_user(email, password)
            if not success:
                self.status_label.configure(
                    text=str(result),
                    text_color="#e74c3c"
                )
                return
            self.status_label.configure(
                text="Cont creat cu succes!",
                text_color="#2ecc71"
            )
            if self.remember_var.get():
                save_device_session(get_device_id(), result["id"], get_device_name())
            else:
                clear_device_session(get_device_id())

            self.master.show_questionnaire(result)

class QuestionnaireFrame(ctk.CTkFrame):
    def __init__(self, master, user):
        super().__init__(master, fg_color="transparent")
        self.master = master
        self.user = user
        self.current_step = 1

        self.profile_data = {
            "gender": "Masculin",
            "age": "",
            "height": "",
            "weight": "",
            "activity_level": "Moderat activ (sport 3-4 ori/săptămână)",
            "nutritional_goal": "Menținere & Stil de viață sănătos",
            "diet_type": "Omnivor",
            "allergies": [],
            "disliked_ingredients": "",
            "cooking_time": "15-30 min",
            "skill_level": "Mediu",
            "appliances": []
        }

        try:
            saved_prefs = json.loads(self.user.get("preferences_json", "{}"))
            if isinstance(saved_prefs, dict):
                self.profile_data.update(saved_prefs)
        except Exception:
            pass

        self.card = ctk.CTkFrame(self, width=680, height=540, corner_radius=16)
        self.card.place(relx=0.5, rely=0.5, anchor="center")

        self.header_frame = ctk.CTkFrame(self.card, fg_color="transparent")
        self.header_frame.pack(fill="x", padx=28, pady=(20, 10))

        self.step_counter_label = ctk.CTkLabel(
            self.header_frame,
            text="Pasul 1 din 3",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#3B8ED0"
        )
        self.step_counter_label.pack(anchor="w")

        self.step_title_label = ctk.CTkLabel(
            self.header_frame,
            text="Profil Fizic & Nivel de Activitate",
            font=ctk.CTkFont(size=20, weight="bold")
        )
        self.step_title_label.pack(anchor="w", pady=(2, 2))

        self.step_subtitle_label = ctk.CTkLabel(
            self.header_frame,
            text="Completează parametrii fizici pentru calculul necesarului caloric și de macronutrienți.",
            font=ctk.CTkFont(size=12),
            text_color="gray70"
        )
        self.step_subtitle_label.pack(anchor="w")

        self.progress_bar = ctk.CTkProgressBar(self.card, width=624, height=8)
        self.progress_bar.pack(padx=28, pady=(0, 12), fill="x")
        self.progress_bar.set(1 / 3)

        self.content_scroll = ctk.CTkScrollableFrame(self.card, width=624, height=330, corner_radius=12)
        self.content_scroll.pack(padx=28, pady=(0, 12), fill="both", expand=True)

        self.status_label = ctk.CTkLabel(
            self.card,
            text="",
            font=ctk.CTkFont(size=12),
            text_color="#e74c3c"
        )
        self.status_label.pack(padx=28, pady=(0, 8))

        self.footer_frame = ctk.CTkFrame(self.card, fg_color="transparent")
        self.footer_frame.pack(fill="x", padx=28, pady=(0, 20))

        self.btn_back = ctk.CTkButton(
            self.footer_frame,
            text="Înapoi",
            width=130,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            command=self.go_back
        )
        self.btn_back.pack(side="left")

        self.btn_next = ctk.CTkButton(
            self.footer_frame,
            text="Înainte",
            width=180,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.go_next
        )
        self.btn_next.pack(side="right")

        self.render_step()

    def clear_content(self):
        self.status_label.configure(text="")
        for widget in self.content_scroll.winfo_children():
            widget.destroy()

    def render_step(self):
        self.clear_content()

        if self.current_step == 1:
            self.step_counter_label.configure(text="Pasul 1 din 3")
            self.step_title_label.configure(text="Profil Fizic & Nivel de Activitate")
            self.step_subtitle_label.configure(text="Completează parametrii fizici pentru calculul necesarului caloric și de macronutrienți.")
            self.progress_bar.set(1 / 3)
            self.btn_back.configure(state="disabled")
            self.btn_next.configure(text="Înainte")
            self.render_step_1()

        elif self.current_step == 2:
            self.step_counter_label.configure(text="Pasul 2 din 3")
            self.step_title_label.configure(text="Obiective Nutriționale & Restricții")
            self.step_subtitle_label.configure(text="Definește direcția nutrițională și restricțiile alimentare pentru rețete adaptate.")
            self.progress_bar.set(2 / 3)
            self.btn_back.configure(state="normal")
            self.btn_next.configure(text="Înainte")
            self.render_step_2()

        elif self.current_step == 3:
            self.step_counter_label.configure(text="Pasul 3 din 3")
            self.step_title_label.configure(text="Logistică Bucătărie & Electrocasnice")
            self.step_subtitle_label.configure(text="Indică timpul disponibil și dotările din bucătărie pentru sugestii fezabile.")
            self.progress_bar.set(3 / 3)
            self.btn_back.configure(state="normal")
            self.btn_next.configure(text="Salvează și finalizează")
            self.render_step_3()

    def render_step_1(self):
        lbl_gender = ctk.CTkLabel(self.content_scroll, text="Gen", font=ctk.CTkFont(size=14, weight="bold"))
        lbl_gender.pack(anchor="w", padx=10, pady=(6, 4))

        self.gender_selector = ctk.CTkSegmentedButton(
            self.content_scroll,
            values=["Masculin", "Feminin", "Croissant"],
            height=36,
            font=ctk.CTkFont(size=13, weight="bold")
        )
        current_gender = self.profile_data.get("gender", "Masculin")
        if current_gender not in ["Masculin", "Feminin", "Croissant"]:
            current_gender = "Masculin"
        self.gender_selector.set(current_gender)
        self.gender_selector.pack(fill="x", padx=10, pady=(0, 16))

        metrics_frame = ctk.CTkFrame(self.content_scroll, fg_color="transparent")
        metrics_frame.pack(fill="x", padx=10, pady=(0, 16))
        metrics_frame.grid_columnconfigure((0, 1, 2), weight=1)

        lbl_age = ctk.CTkLabel(metrics_frame, text="Vârstă (ani)", font=ctk.CTkFont(size=13, weight="bold"))
        lbl_age.grid(row=0, column=0, padx=6, pady=(0, 4), sticky="w")
        self.entry_age = ctk.CTkEntry(metrics_frame, placeholder_text="ex: 28", height=38)
        self.entry_age.grid(row=1, column=0, padx=6, sticky="ew")
        if self.profile_data.get("age"):
            self.entry_age.insert(0, str(self.profile_data["age"]))

        lbl_height = ctk.CTkLabel(metrics_frame, text="Înălțime (cm)", font=ctk.CTkFont(size=13, weight="bold"))
        lbl_height.grid(row=0, column=1, padx=6, pady=(0, 4), sticky="w")
        self.entry_height = ctk.CTkEntry(metrics_frame, placeholder_text="ex: 175", height=38)
        self.entry_height.grid(row=1, column=1, padx=6, sticky="ew")
        if self.profile_data.get("height"):
            self.entry_height.insert(0, str(self.profile_data["height"]))

        lbl_weight = ctk.CTkLabel(metrics_frame, text="Greutate (kg)", font=ctk.CTkFont(size=13, weight="bold"))
        lbl_weight.grid(row=0, column=2, padx=6, pady=(0, 4), sticky="w")
        self.entry_weight = ctk.CTkEntry(metrics_frame, placeholder_text="ex: 72", height=38)
        self.entry_weight.grid(row=1, column=2, padx=6, sticky="ew")
        if self.profile_data.get("weight"):
            self.entry_weight.insert(0, str(self.profile_data["weight"]))

        lbl_activity = ctk.CTkLabel(self.content_scroll, text="Nivel de activitate fizică / sport", font=ctk.CTkFont(size=14, weight="bold"))
        lbl_activity.pack(anchor="w", padx=10, pady=(6, 4))

        activity_options = [
            "Sedentar (fără sport, muncă de birou)",
            "Ușor activ (sport 1-2 ori/săptămână)",
            "Moderat activ (sport 3-4 ori/săptămână)",
            "Foarte activ (sport 5-6 ori/săptămână)",
            "Performanță / Intens (antrenamente zilnice)"
        ]
        self.opt_activity = ctk.CTkOptionMenu(
            self.content_scroll,
            values=activity_options,
            height=38,
            font=ctk.CTkFont(size=13)
        )
        saved_activity = self.profile_data.get("activity_level", activity_options[2])
        if saved_activity in activity_options:
            self.opt_activity.set(saved_activity)
        else:
            self.opt_activity.set(activity_options[2])
        self.opt_activity.pack(fill="x", padx=10, pady=(0, 10))

    def render_step_2(self):
        lbl_goal = ctk.CTkLabel(self.content_scroll, text="Obiectiv nutrițional principal", font=ctk.CTkFont(size=14, weight="bold"))
        lbl_goal.pack(anchor="w", padx=10, pady=(6, 4))

        goal_options = [
            "Slăbire / Deficit caloric",
            "Menținere & Stil de viață sănătos",
            "Masă musculară / Surplus caloric",
            "Energie & Performanță sportivă",
            "Buget redus / Studențesc"
        ]
        self.opt_goal = ctk.CTkOptionMenu(
            self.content_scroll,
            values=goal_options,
            height=38,
            font=ctk.CTkFont(size=13)
        )
        saved_goal = self.profile_data.get("nutritional_goal", goal_options[1])
        if saved_goal in goal_options:
            self.opt_goal.set(saved_goal)
        else:
            self.opt_goal.set(goal_options[1])
        self.opt_goal.pack(fill="x", padx=10, pady=(0, 16))

        lbl_diet = ctk.CTkLabel(self.content_scroll, text="Tip de dietă", font=ctk.CTkFont(size=14, weight="bold"))
        lbl_diet.pack(anchor="w", padx=10, pady=(6, 4))

        diet_options = ["Omnivor", "Vegetarian", "Vegan", "Pescarian", "Keto", "High-Protein"]
        self.opt_diet = ctk.CTkOptionMenu(
            self.content_scroll,
            values=diet_options,
            height=38,
            font=ctk.CTkFont(size=13)
        )
        saved_diet = self.profile_data.get("diet_type", "Omnivor")
        if saved_diet in diet_options:
            self.opt_diet.set(saved_diet)
        else:
            self.opt_diet.set("Omnivor")
        self.opt_diet.pack(fill="x", padx=10, pady=(0, 16))

        lbl_allergies = ctk.CTkLabel(self.content_scroll, text="Alergii și intoleranțe alimentare", font=ctk.CTkFont(size=14, weight="bold"))
        lbl_allergies.pack(anchor="w", padx=10, pady=(6, 6))

        allergies_box = ctk.CTkFrame(self.content_scroll, corner_radius=10)
        allergies_box.pack(fill="x", padx=10, pady=(0, 16))
        allergies_box.grid_columnconfigure((0, 1), weight=1)

        self.allergy_vars = {}
        allergy_list = ["Gluten", "Lactoză", "Nuci/Arahide", "Fructe de mare", "Ouă", "Soia"]
        saved_allergies = self.profile_data.get("allergies", [])

        for idx, item in enumerate(allergy_list):
            is_checked = item in saved_allergies
            var = ctk.BooleanVar(value=is_checked)
            self.allergy_vars[item] = var
            chk = ctk.CTkCheckBox(allergies_box, text=item, variable=var, font=ctk.CTkFont(size=13))
            row = idx // 2
            col = idx % 2
            chk.grid(row=row, column=col, padx=16, pady=10, sticky="w")

        lbl_disliked = ctk.CTkLabel(self.content_scroll, text="Ingrediente neplăcute / interzise", font=ctk.CTkFont(size=14, weight="bold"))
        lbl_disliked.pack(anchor="w", padx=10, pady=(6, 4))

        self.entry_disliked = ctk.CTkEntry(
            self.content_scroll,
            placeholder_text="ex: ciuperci, coriandru, măsline, ceapă crudă",
            height=38,
            font=ctk.CTkFont(size=13)
        )
        self.entry_disliked.pack(fill="x", padx=10, pady=(0, 10))
        if self.profile_data.get("disliked_ingredients"):
            self.entry_disliked.insert(0, str(self.profile_data["disliked_ingredients"]))

    def render_step_3(self):
        lbl_time = ctk.CTkLabel(self.content_scroll, text="Timp maxim de gătire per masă", font=ctk.CTkFont(size=14, weight="bold"))
        lbl_time.pack(anchor="w", padx=10, pady=(6, 4))

        time_options = ["Sub 15 min", "15-30 min", "30-60 min", "Peste 60 min (Weekend chef)"]
        self.seg_cooking_time = ctk.CTkSegmentedButton(
            self.content_scroll,
            values=time_options,
            height=36,
            font=ctk.CTkFont(size=12, weight="bold")
        )
        saved_time = self.profile_data.get("cooking_time", "15-30 min")
        if saved_time in time_options:
            self.seg_cooking_time.set(saved_time)
        else:
            self.seg_cooking_time.set("15-30 min")
        self.seg_cooking_time.pack(fill="x", padx=10, pady=(0, 16))

        lbl_skill = ctk.CTkLabel(self.content_scroll, text="Nivel de experiență în bucătărie", font=ctk.CTkFont(size=14, weight="bold"))
        lbl_skill.pack(anchor="w", padx=10, pady=(6, 4))

        skill_options = ["Începător", "Mediu", "Avansat"]
        self.seg_skill = ctk.CTkSegmentedButton(
            self.content_scroll,
            values=skill_options,
            height=36,
            font=ctk.CTkFont(size=13, weight="bold")
        )
        saved_skill = self.profile_data.get("skill_level", "Mediu")
        if saved_skill in skill_options:
            self.seg_skill.set(saved_skill)
        else:
            self.seg_skill.set("Mediu")
        self.seg_skill.pack(fill="x", padx=10, pady=(0, 16))

        lbl_appliances = ctk.CTkLabel(
            self.content_scroll,
            text="Electrocasnice disponibile & Model specific (opțional)",
            font=ctk.CTkFont(size=14, weight="bold")
        )
        lbl_appliances.pack(anchor="w", padx=10, pady=(6, 6))

        appliances_box = ctk.CTkFrame(self.content_scroll, corner_radius=10)
        appliances_box.pack(fill="x", padx=10, pady=(0, 10))
        appliances_box.grid_columnconfigure(0, weight=1)
        appliances_box.grid_columnconfigure(1, weight=1)

        available_appliances = [
            "Cuptor clasic",
            "Plită (Gaz / Inducție)",
            "Airfryer",
            "Cuptor cu microunde",
            "Blender / NutriBullet",
            "Robot de bucătărie",
            "Multicooker / Instant Pot",
            "Grill electric / Sandwich Maker"
        ]

        saved_appliances_map = {}
        raw_saved_appliances = self.profile_data.get("appliances", [])
        if isinstance(raw_saved_appliances, list):
            for item in raw_saved_appliances:
                if isinstance(item, dict) and "name" in item:
                    saved_appliances_map[item["name"]] = item.get("model", "")
                elif isinstance(item, str):
                    saved_appliances_map[item] = ""
        elif isinstance(raw_saved_appliances, dict):
            saved_appliances_map = raw_saved_appliances

        self.appliance_widgets = {}
        for idx, app_name in enumerate(available_appliances):
            is_checked = app_name in saved_appliances_map
            chk_var = ctk.BooleanVar(value=is_checked)
            chk = ctk.CTkCheckBox(
                appliances_box,
                text=app_name,
                variable=chk_var,
                font=ctk.CTkFont(size=13)
            )
            chk.grid(row=idx, column=0, padx=(14, 10), pady=7, sticky="w")

            entry = ctk.CTkEntry(
                appliances_box,
                placeholder_text="Model (ex: Philips XXL, Tefal, Bosch...)",
                height=32,
                font=ctk.CTkFont(size=12)
            )
            if is_checked and saved_appliances_map[app_name]:
                entry.insert(0, saved_appliances_map[app_name])
            entry.grid(row=idx, column=1, padx=(6, 14), pady=7, sticky="ew")

            self.appliance_widgets[app_name] = {
                "var": chk_var,
                "entry": entry
            }

    def save_current_inputs(self):
        if self.current_step == 1:
            self.profile_data["gender"] = self.gender_selector.get()
            self.profile_data["age"] = self.entry_age.get().strip()
            self.profile_data["height"] = self.entry_height.get().strip()
            self.profile_data["weight"] = self.entry_weight.get().strip()
            self.profile_data["activity_level"] = self.opt_activity.get()
        elif self.current_step == 2:
            self.profile_data["nutritional_goal"] = self.opt_goal.get()
            self.profile_data["diet_type"] = self.opt_diet.get()
            self.profile_data["allergies"] = [name for name, var in self.allergy_vars.items() if var.get()]
            self.profile_data["disliked_ingredients"] = self.entry_disliked.get().strip()
        elif self.current_step == 3:
            self.profile_data["cooking_time"] = self.seg_cooking_time.get()
            self.profile_data["skill_level"] = self.seg_skill.get()
            selected_appliances = []
            for name, controls in self.appliance_widgets.items():
                if controls["var"].get():
                    model_text = controls["entry"].get().strip()
                    selected_appliances.append({"name": name, "model": model_text})
            self.profile_data["appliances"] = selected_appliances

    def validate_step(self):
        if self.current_step == 1:
            age_str = self.entry_age.get().strip()
            height_str = self.entry_height.get().strip()
            weight_str = self.entry_weight.get().strip()

            if not age_str or not height_str or not weight_str:
                self.status_label.configure(text="Te rugăm să completezi vârsta, înălțimea și greutatea.")
                return False

            try:
                age_val = int(age_str)
                height_val = float(height_str)
                weight_val = float(weight_str)
            except ValueError:
                self.status_label.configure(text="Vârsta, înălțimea și greutatea trebuie să fie valori numerice valide.")
                return False

            if not (10 <= age_val <= 120):
                self.status_label.configure(text="Te rugăm să introduci o vârstă validă (între 10 și 120 ani).")
                return False

            if not (50 <= height_val <= 260):
                self.status_label.configure(text="Te rugăm să introduci o înălțime validă (între 50 și 260 cm).")
                return False

            if not (20 <= weight_val <= 350):
                self.status_label.configure(text="Te rugăm să introduci o greutate validă (între 20 și 350 kg).")
                return False

        return True

    def go_back(self):
        if self.current_step > 1:
            self.save_current_inputs()
            self.current_step -= 1
            self.render_step()

    def go_next(self):
        if not self.validate_step():
            return

        self.save_current_inputs()

        if self.current_step < 3:
            self.current_step += 1
            self.render_step()
        else:
            save_preferences(self.user["id"], self.profile_data)
            refreshed = get_user_by_id(self.user["id"])
            if refreshed:
                self.user = refreshed
            else:
                self.user["onboarding_completed"] = 1
                self.user["preferences_json"] = json.dumps(self.profile_data)
            self.master.show_dashboard(self.user)

class CookingModeModal(ctk.CTkToplevel):
    def __init__(self, master, recipe, ai_mode=False):
        super().__init__(master)
        self.recipe = recipe
        self.ai_mode = ai_mode

        # Extragem aparatele și modelele exacte completate de utilizator în chestionar
        self.user_appliances = []
        self.user_appliance_models = {}
        self.current_adaptation = None
        self._adapt_request_id = 0
        self._adapt_queue: queue.Queue = queue.Queue()
        self._closed = False
        master_user = getattr(master, "user", None)
        if master_user:
            try:
                prefs = json.loads(master_user.get("preferences_json", "{}"))
                raw_apps = prefs.get("appliances", [])
                for item in raw_apps:
                    if isinstance(item, dict) and "name" in item:
                        self.user_appliances.append(item["name"])
                        if item.get("model"):
                            self.user_appliance_models[item["name"]] = str(item["model"]).strip()
                    elif isinstance(item, str):
                        self.user_appliances.append(item)
            except Exception:
                pass

        all_supported = [
            "Airfryer",
            "Cuptor clasic",
            "Plită (Gaz / Inducție)",
            "Cuptor cu microunde",
            "Multicooker / Instant Pot",
            "Grill electric / Sandwich Maker"
        ]

        # Ordonăm lista: aparatele din chestionarul utilizatorului primele
        owned_supported = [a for a in all_supported if a in self.user_appliances]
        other_supported = [a for a in all_supported if a not in self.user_appliances]
        self.appliances_list = owned_supported + other_supported if owned_supported else all_supported

        orig_app = recipe.get("appliance") or "Plită (Gaz / Inducție)"
        matched_app = orig_app
        for a in all_supported:
            if a.lower() in orig_app.lower() or orig_app.lower() in a.lower():
                matched_app = a
                break

        # Dacă suntem în modul AI și utilizatorul NU are aparatul original al rețetei,
        # dar deține alte aparate din chestionar, selectăm automat aparatul utilizatorului!
        if self.ai_mode and owned_supported and matched_app not in owned_supported:
            self.selected_appliance = owned_supported[0]
        else:
            self.selected_appliance = matched_app

        self.title(f"Mod Gătit: {recipe['title']}")
        self.geometry("680x640")
        self.minsize(600, 520)
        self.transient(master.winfo_toplevel())
        self.grab_set()

        self.steps = self.parse_steps(recipe.get("instructions", ""))
        self.current_step_idx = 0

        self.remaining_seconds = 0
        self.initial_seconds = 0
        self.timer_running = False
        self.timer_job = None

        self.protocol("WM_DELETE_WINDOW", self.on_close)

        # Header + Progres
        self.header_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.header_frame.pack(fill="x", padx=24, pady=(16, 6))

        top_row = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        top_row.pack(fill="x")

        self.recipe_title_lbl = ctk.CTkLabel(
            top_row,
            text=recipe["title"],
            font=ctk.CTkFont(size=18, weight="bold"),
            anchor="w"
        )
        self.recipe_title_lbl.pack(side="left")

        # Comutator Mod Normal / Asistat AI
        self.mode_selector = ctk.CTkSegmentedButton(
            top_row,
            values=["Normal", "Asistat AI"],
            height=32,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.on_mode_change
        )
        self.mode_selector.set("Asistat AI" if self.ai_mode else "Normal")
        self.mode_selector.pack(side="right")

        # Panou AI pentru electrocasnice (afisat in modul AI)
        self.ai_bar = ctk.CTkFrame(self, corner_radius=10, fg_color=("#ede7f6", "#2d203a"))
        self.build_ai_bar()
        if self.ai_mode:
            self.ai_bar.pack(fill="x", padx=24, pady=(4, 8))

        self.step_counter_lbl = ctk.CTkLabel(
            self.header_frame,
            text="",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#3B8ED0"
        )
        self.step_counter_lbl.pack(anchor="w", pady=(4, 4))

        self.progress_bar = ctk.CTkProgressBar(self, height=10)
        self.progress_bar.pack(fill="x", padx=24, pady=(0, 14))

        # Cardul cu textul pasului curent
        self.step_card = ctk.CTkFrame(self, corner_radius=14)
        self.step_card.pack(fill="both", expand=True, padx=24, pady=(0, 14))

        self.step_text_lbl = ctk.CTkLabel(
            self.step_card,
            text="",
            font=ctk.CTkFont(size=16),
            wraplength=530,
            justify="left",
            anchor="nw"
        )
        self.step_text_lbl.pack(fill="both", expand=True, padx=20, pady=20)

        # Secțiunea Timer Integrat
        self.timer_card = ctk.CTkFrame(self, corner_radius=12, fg_color=("#e8eef5", "#1e2733"))
        self.timer_card.pack(fill="x", padx=24, pady=(0, 16))

        self.timer_info_lbl = ctk.CTkLabel(
            self.timer_card,
            text="Cronometru pas",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="gray70"
        )
        self.timer_info_lbl.pack(pady=(10, 2))

        self.timer_display_entry = ctk.CTkEntry(
            self.timer_card,
            width=190,
            height=48,
            font=ctk.CTkFont(size=32, weight="bold"),
            text_color="#2ecc71",
            justify="center",
            fg_color=("white", "#161d26"),
            border_width=1
        )
        self.timer_display_entry.pack(pady=(2, 8))
        self.timer_display_entry.bind("<FocusIn>", self.on_timer_focus_in)
        self.timer_display_entry.bind("<Return>", self.apply_typed_time)
        self.timer_display_entry.bind("<FocusOut>", self.apply_typed_time)

        self.timer_controls = ctk.CTkFrame(self.timer_card, fg_color="transparent")
        self.timer_controls.pack(pady=(0, 12))

        self.btn_minus_min = ctk.CTkButton(
            self.timer_controls,
            text="-1 min",
            width=70,
            height=32,
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            command=lambda: self.adjust_timer(-60)
        )
        self.btn_minus_min.pack(side="left", padx=4)

        self.btn_start_pause = ctk.CTkButton(
            self.timer_controls,
            text="▶ Start Timer",
            width=125,
            height=32,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.toggle_timer
        )
        self.btn_start_pause.pack(side="left", padx=6)

        self.btn_reset_timer = ctk.CTkButton(
            self.timer_controls,
            text="Reset",
            width=75,
            height=32,
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            command=self.reset_timer
        )
        self.btn_reset_timer.pack(side="left", padx=4)

        self.btn_plus_min = ctk.CTkButton(
            self.timer_controls,
            text="+1 min",
            width=70,
            height=32,
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            command=lambda: self.adjust_timer(60)
        )
        self.btn_plus_min.pack(side="left", padx=4)

        # Butoane navigare pași
        self.nav_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.nav_frame.pack(fill="x", padx=24, pady=(0, 20))

        self.btn_prev = ctk.CTkButton(
            self.nav_frame,
            text="← Pasul anterior",
            width=150,
            height=40,
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.prev_step
        )
        self.btn_prev.pack(side="left")

        self.btn_next = ctk.CTkButton(
            self.nav_frame,
            text="Pasul următor →",
            width=180,
            height=40,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.next_step
        )
        self.btn_next.pack(side="right")

        self.render_current_step()

    def parse_steps(self, instructions_text):
        lines = [line.strip() for line in instructions_text.splitlines() if line.strip()]
        cleaned_steps = []
        for line in lines:
            # Elimină numerotarea redundantă de tip "1. " de la început, o afișăm noi clar în header
            step_clean = re.sub(r"^\d+[\.\)]\s*", "", line)
            cleaned_steps.append(step_clean)
        return cleaned_steps if cleaned_steps else ["Urmează instrucțiunile rețetei."]

    def extract_duration_seconds(self, text):
        """Detectează automat durate în minute sau secunde din textul pasului."""
        # Caută pattern-uri de tip: "15 min", "20-25 de minute", "1.5 - 2 minute"
        min_match = re.search(
            r"(\d+(?:[\.,]\d+)?)\s*(?:-\s*\d+(?:[\.,]\d+)?)?\s*(?:de\s+)?(?:minute|minut|min)\b",
            text,
            re.IGNORECASE
        )
        if min_match:
            minutes_val = float(min_match.group(1).replace(",", "."))
            return int(round(minutes_val * 60))

        sec_match = re.search(
            r"(\d+)\s*(?:-\s*\d+)?\s*(?:de\s+)?(?:secunde|secunda|sec)\b",
            text,
            re.IGNORECASE
        )
        if sec_match:
            return int(sec_match.group(1))

        return 0

    def format_time(self, total_seconds):
        mins = total_seconds // 60
        secs = total_seconds % 60
        return f"{mins:02d}:{secs:02d}"

    def set_timer_display(self, text, color=None):
        """Actualizează textul și culoarea din câmpul cronometrului."""
        self.timer_display_entry.configure(state="normal")
        self.timer_display_entry.delete(0, "end")
        self.timer_display_entry.insert(0, text)
        if color:
            self.timer_display_entry.configure(text_color=color)
        if self.timer_running:
            self.timer_display_entry.configure(state="disabled")

    def on_timer_focus_in(self, event=None):
        """Pune pauză automat dacă dai click să editezi în timp ce merge cronometrul."""
        if self.timer_running:
            self.stop_timer_job()
            self.btn_start_pause.configure(text="▶ Continuă", fg_color="#27ae60", hover_color="#219653")
            self.timer_display_entry.configure(state="normal")

    def apply_typed_time(self, event=None):
        """Acceptă formate de tip '15' (15 min) sau '12:30' (12 min 30 sec)."""
        if self.timer_running:
            return

        raw = self.timer_display_entry.get().strip().replace("— GATA!", "").strip()
        total_sec = None

        if ":" in raw:
            parts = raw.split(":")
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                mins = int(parts[0])
                secs = min(59, int(parts[1]))
                total_sec = mins * 60 + secs
        elif raw.isdigit():
            # Dacă scrii doar un număr (ex: "15"), îl interpretează ca 15 minute
            total_sec = int(raw) * 60

        if total_sec is not None:
            self.remaining_seconds = max(0, total_sec)
            self.initial_seconds = self.remaining_seconds
            self.timer_info_lbl.configure(
                text=f"Timp setat manual: {self.format_time(self.remaining_seconds)}"
                if self.remaining_seconds > 0 else "Cronometru pas"
            )

        self.set_timer_display(
            self.format_time(self.remaining_seconds),
            color="#2ecc71" if self.remaining_seconds > 0 else "gray60"
        )
        if event and str(event.keysym) == "Return":
            self.focus()  # Scoate cursorul din căsuță la apăsarea Enter

    def stop_timer_job(self):
        self.timer_running = False
        if self.timer_job is not None:
            try:
                self.after_cancel(self.timer_job)
            except Exception:
                pass
            self.timer_job = None

    def build_ai_bar(self):
        for w in self.ai_bar.winfo_children():
            w.destroy()

        top = ctk.CTkFrame(self.ai_bar, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(8, 4))

        lbl = ctk.CTkLabel(
            top,
            text="Gătești cu:",
            font=ctk.CTkFont(size=12, weight="bold")
        )
        lbl.pack(side="left", padx=(0, 8))

        self.appliance_menu = ctk.CTkOptionMenu(
            top,
            values=self.appliances_list,
            height=30,
            font=ctk.CTkFont(size=12),
            command=self.on_appliance_change
        )
        self.appliance_menu.set(self.selected_appliance)
        self.appliance_menu.pack(side="left", padx=(0, 8))

        is_owned = self.selected_appliance in self.user_appliances
        user_model = self.user_appliance_models.get(self.selected_appliance, "")
        owned_label = (
            f"{user_model}" if (is_owned and user_model)
            else ("Din chestionarul tău" if is_owned else "Selectat manual")
        )
        badge_owned = ctk.CTkLabel(
            top,
            text=owned_label,
            corner_radius=6,
            fg_color=("#c8e6c9", "#1e4620") if is_owned else ("#e0e0e0", "#374151"),
            text_color=("#1b5e20", "#a9dfbf") if is_owned else ("#374151", "#d1d5db"),
            font=ctk.CTkFont(size=11, weight="bold")
        )
        badge_owned.pack(side="left", padx=(0, 6))

        if (
            self.current_adaptation
            and self.current_adaptation.get("target_appliance") == self.selected_appliance
            and self.current_adaptation.get("user_model", "") == user_model
        ):
            adaptation = self.current_adaptation
        else:
            adaptation = adapt_recipe_for_appliance(self.recipe, self.selected_appliance)
            if self.ai_mode and get_configured_api_key()[0]:
                self._request_gemini_appliance_adaptation(self.selected_appliance, user_model)

        badge_temp = ctk.CTkLabel(
            top,
            text=f" Temp: {adaptation['adapted_temperature']} ",
            corner_radius=6,
            fg_color=("#d1c4e9", "#4a148c"),
            text_color=("#311b92", "#e1bee7"),
            font=ctk.CTkFont(size=11, weight="bold")
        )
        badge_temp.pack(side="left", padx=4)

        badge_time = ctk.CTkLabel(
            top,
            text=f" Timp: {adaptation['adapted_time']} min ",
            corner_radius=6,
            fg_color=("#c8e6c9", "#1b5e20"),
            text_color=("#1b5e20", "#c8e6c9"),
            font=ctk.CTkFont(size=11, weight="bold")
        )
        badge_time.pack(side="left", padx=4)

        first_tip = adaptation["chef_tips"][0] if adaptation["chef_tips"] else ""
        src_note = "Gemini AI" if adaptation.get("used_gemini") else "Estimare locală"
        self.tip_lbl = ctk.CTkLabel(
            self.ai_bar,
            text=f"{src_note}: {first_tip}",
            font=ctk.CTkFont(size=11),
            text_color=("gray30", "gray75"),
            wraplength=620,
            justify="left",
            anchor="w"
        )
        self.tip_lbl.pack(fill="x", padx=14, pady=(0, 8))

    def _request_gemini_appliance_adaptation(self, target_appliance: str, user_model: str):
        self._adapt_request_id += 1
        req_id = self._adapt_request_id

        def worker():
            res = adapt_recipe_with_gemini(self.recipe, target_appliance, user_model=user_model)
            self._adapt_queue.put((req_id, res))

        threading.Thread(target=worker, daemon=True).start()
        self.after(80, self._poll_adaptation_queue)

    def _poll_adaptation_queue(self):
        if self._closed or not self.winfo_exists():
            return
        try:
            req_id, res = self._adapt_queue.get_nowait()
        except queue.Empty:
            self.after(80, self._poll_adaptation_queue)
            return
        if req_id != self._adapt_request_id:
            return
        self.current_adaptation = res
        self.build_ai_bar()
        self.render_current_step()

    def on_appliance_change(self, choice):
        self.selected_appliance = choice
        self.current_adaptation = None
        self.build_ai_bar()
        self.render_current_step()

    def on_mode_change(self, choice):
        self.ai_mode = (choice == "Asistat AI")
        if self.ai_mode:
            self.ai_bar.pack(fill="x", padx=24, pady=(4, 8), before=self.step_card)
        else:
            self.ai_bar.pack_forget()
        self.render_current_step()

    def render_current_step(self):
        self.stop_timer_job()
        total = len(self.steps)
        current_num = self.current_step_idx + 1
        step_text = self.steps[self.current_step_idx]

        self.step_counter_lbl.configure(text=f"Pasul {current_num} din {total}")
        self.progress_bar.set(current_num / total)

        detected_sec = self.extract_duration_seconds(step_text)

        if self.ai_mode:
            adapt = (
                self.current_adaptation
                if (self.current_adaptation and self.current_adaptation.get("target_appliance") == self.selected_appliance)
                else adapt_recipe_for_appliance(self.recipe, self.selected_appliance)
            )
            gemini_steps = adapt.get("adapted_steps") or []
            matched_g_step = next(
                (gs for gs in gemini_steps if gs.get("step_number") == current_num),
                gemini_steps[self.current_step_idx] if self.current_step_idx < len(gemini_steps) else None,
            )

            if matched_g_step and matched_g_step.get("adapted_instruction"):
                self.step_text_lbl.configure(text=matched_g_step["adapted_instruction"])
                adapted_sec = int(matched_g_step.get("adapted_duration_sec") or 0)
                thermal_step = bool(matched_g_step.get("is_thermal"))
            else:
                self.step_text_lbl.configure(text=step_text)
                thermal_step = is_thermal_step(step_text)
                time_factor = adapt["time_factor"]
                adapted_sec = int(round(detected_sec * time_factor)) if (detected_sec > 0 and thermal_step) else detected_sec

            self.initial_seconds = adapted_sec
            self.remaining_seconds = adapted_sec
            self.set_timer_display(
                self.format_time(self.remaining_seconds),
                color="#8e44ad" if adapted_sec > 0 else "gray60"
            )
            self.btn_start_pause.configure(text="▶ Start Timer", fg_color="#8e44ad", hover_color="#7d3c98")

            if adapted_sec > 0 and not thermal_step:
                self.timer_info_lbl.configure(
                    text=f"Pas pregătire (timp neschimbat): {self.format_time(adapted_sec)}"
                )
            elif adapted_sec > 0:
                model_lbl = self.user_appliance_models.get(self.selected_appliance, "")
                app_tag = f"{self.selected_appliance} ({model_lbl})" if model_lbl else self.selected_appliance
                self.timer_info_lbl.configure(
                    text=f"Timp adaptat ({app_tag}): {self.format_time(adapted_sec)} (orig: {self.format_time(detected_sec)}) | Temp: {adapt['adapted_temperature']}"
                )
            else:
                self.timer_info_lbl.configure(
                    text=f"Temp recomandată: {adapt['adapted_temperature']} | Dă click pe cifre pentru durata manuală"
                )
        else:
            self.step_text_lbl.configure(text=step_text)
            self.initial_seconds = detected_sec
            self.remaining_seconds = detected_sec
            self.set_timer_display(
                self.format_time(self.remaining_seconds),
                color="#2ecc71" if detected_sec > 0 else "gray60"
            )
            self.btn_start_pause.configure(text="▶ Start Timer", fg_color="#27ae60", hover_color="#219653")

            if detected_sec > 0:
                self.timer_info_lbl.configure(
                    text=f"Timp detectat automat: {self.format_time(detected_sec)} (poți edita direct cifrele)"
                )
            else:
                self.timer_info_lbl.configure(
                    text="Dă click pe cifre pentru a scrie durata (ex: 15 sau 05:30)"
                )

        self.btn_prev.configure(state="normal" if self.current_step_idx > 0 else "disabled")
        if self.current_step_idx == total - 1:
            self.btn_next.configure(
                text="Finalizează rețeta",
                fg_color="#27ae60",
                hover_color="#219653"
            )
        else:
            self.btn_next.configure(
                text="Pasul următor →",
                fg_color=("#3B8ED0", "#1f6aa5"),
                hover_color=("#36719F", "#144870")
            )

    def adjust_timer(self, delta_seconds):
        if not self.timer_running:
            self.apply_typed_time()
        self.remaining_seconds = max(0, self.remaining_seconds + delta_seconds)
        if not self.timer_running:
            self.initial_seconds = self.remaining_seconds
        self.set_timer_display(
            self.format_time(self.remaining_seconds),
            color="#2ecc71" if self.remaining_seconds > 0 else "gray60"
        )

    def toggle_timer(self):
        if self.timer_running:
            self.stop_timer_job()
            self.timer_display_entry.configure(state="normal")
            self.btn_start_pause.configure(text="▶ Continuă", fg_color="#27ae60", hover_color="#219653")
        else:
            self.apply_typed_time()  # Preia valoarea scrisă chiar dacă nu ai apăsat Enter înainte de Start
            if self.remaining_seconds <= 0:
                return
            self.timer_running = True
            self.btn_start_pause.configure(text="Pauză", fg_color="#e67e22", hover_color="#d35400")
            self.set_timer_display(self.format_time(self.remaining_seconds), color="#3B8ED0")
            self.tick_timer()

    def tick_timer(self):
        if not self.timer_running:
            return

        if self.remaining_seconds > 0:
            self.remaining_seconds -= 1
            self.set_timer_display(self.format_time(self.remaining_seconds))
            self.timer_job = self.after(1000, self.tick_timer)
        else:
            self.stop_timer_job()
            self.set_timer_display("00:00", color="#e74c3c")
            self.timer_info_lbl.configure(text="Timpul pentru acest pas a expirat!")
            self.btn_start_pause.configure(text="▶ Start Timer", fg_color="#27ae60", hover_color="#219653")
            try:
                self.bell()
            except Exception:
                pass

    def reset_timer(self):
        self.stop_timer_job()
        self.remaining_seconds = self.initial_seconds
        self.set_timer_display(
            self.format_time(self.remaining_seconds),
            color="#2ecc71" if self.remaining_seconds > 0 else "gray60"
        )
        self.btn_start_pause.configure(text="▶ Start Timer", fg_color="#27ae60", hover_color="#219653")

    def prev_step(self):
        if self.current_step_idx > 0:
            self.current_step_idx -= 1
            self.render_current_step()

    def next_step(self):
        if self.current_step_idx < len(self.steps) - 1:
            self.current_step_idx += 1
            self.render_current_step()
        else:
            self.on_close()

    def on_close(self):
        self._closed = True
        self.stop_timer_job()
        self.destroy()
class DashboardFrame(ctk.CTkFrame):
    def __init__(self, master, user):
        super().__init__(master, fg_color="transparent")
        self.master = master
        self.user = user
        self.active_tab = "all"
        self.current_search_query = ""
        self.filter_author_id = None
        self.filter_author_name = ""
        self.page_size = 25
        self.current_page = 1

        self.sidebar = ctk.CTkFrame(self, width=220, corner_radius=0)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        self.brand_label = ctk.CTkLabel(
            self.sidebar,
            text="Organizator de rețete",
            font=ctk.CTkFont(size=17, weight="bold")
        )
        self.brand_label.pack(padx=20, pady=(18, 12), anchor="w")

        self.account_card = ctk.CTkFrame(self.sidebar, corner_radius=8, fg_color=("#e6e6e6", "#2a2d32"))
        self.account_card.pack(fill="x", padx=16, pady=(0, 14))

        self.account_tag = ctk.CTkLabel(
            self.account_card,
            text="Utilizator conectat",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color="gray70"
        )
        self.account_tag.pack(padx=12, pady=(8, 2), anchor="w")

        display_name = self.user.get("display_name") or self.user["email"].split("@")[0]
        username = self.user.get("username") or self.user["email"].split("@")[0]
        self.email_display = ctk.CTkLabel(
            self.account_card,
            text=f"{display_name}\n@{username}",
            font=ctk.CTkFont(size=12, weight="bold"),
            wraplength=170,
            justify="left"
        )
        self.email_display.pack(padx=12, pady=(0, 6), anchor="w")

        self.btn_my_profile = ctk.CTkButton(
            self.account_card,
            text="Profilul Meu",
            height=26,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=("gray75", "gray32"),
            hover_color=("gray65", "gray42"),
            command=lambda: self.open_profile_modal(self.user["id"])
        )
        self.btn_my_profile.pack(fill="x", padx=10, pady=(0, 8))

        self.nav_buttons = {}

        nav_items = [
            ("all", "Toate Rețetele"),
            ("community", "Comunitate"),
            ("favorites", "Favorite"),
            ("my_recipes", "Rețetele Mele"),
            ("my_drafts", "Drafturile Mele"),
            ("meal_plan", "Plan de Mese"),
            ("pantry_shopping", "Cămară & Listă"),
            ("ai_chef", "AI Chef Studio"),
        ]
        for key, label in nav_items:
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                height=34,
                anchor="w",
                font=ctk.CTkFont(size=13, weight="bold"),
                command=lambda k=key: self.switch_tab(k)
            )
            btn.pack(fill="x", padx=16, pady=3)
            self.nav_buttons[key] = btn

        self.btn_edit_profile = ctk.CTkButton(
            self.sidebar,
            text="Editează Chestionar",
            height=34,
            anchor="w",
            font=ctk.CTkFont(size=13),
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            command=lambda: self.master.show_questionnaire(self.user)
        )
        self.btn_edit_profile.pack(fill="x", padx=16, pady=(6, 4))

        self.logout_btn = ctk.CTkButton(
            self.sidebar,
            text="Deconectare",
            height=36,
            fg_color="#c0392b",
            hover_color="#962d22",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.handle_logout
        )
        self.logout_btn.pack(side="bottom", fill="x", padx=16, pady=20)

        self.main_content = ctk.CTkFrame(self, fg_color="transparent")
        self.main_content.pack(side="right", fill="both", expand=True, padx=22, pady=18)

        self.tdee_banner = ctk.CTkFrame(self.main_content, corner_radius=10, fg_color=("#3B8ED0", "#1f6aa5"), height=46)
        self.tdee_banner.pack(fill="x", pady=(0, 12))
        self.tdee_banner.pack_propagate(False)

        self.tdee_label = ctk.CTkLabel(
            self.tdee_banner,
            text=self.get_tdee_banner_text(),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="white"
        )
        self.tdee_label.pack(expand=True)

        self.recipe_view_container = ctk.CTkFrame(self.main_content, fg_color="transparent")
        self.recipe_view_container.pack(fill="both", expand=True)

        self.search_frame = ctk.CTkFrame(self.recipe_view_container, fg_color="transparent")
        self.search_frame.pack(fill="x", pady=(0, 8))

        self.search_entry = ctk.CTkEntry(
            self.search_frame,
            placeholder_text="Caută după titlu, ingredient sau tag (ex: pui, rapid, usturoi)...",
            height=38,
            font=ctk.CTkFont(size=13)
        )
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.search_entry.bind("<Return>", lambda event: self.handle_search())

        self.btn_search = ctk.CTkButton(
            self.search_frame,
            text="Caută",
            width=80,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.handle_search
        )
        self.btn_search.pack(side="left", padx=(0, 8))

        self.btn_reset = ctk.CTkButton(
            self.search_frame,
            text="Resetează",
            width=85,
            height=38,
            fg_color=("gray70", "gray35"),
            hover_color=("gray60", "gray45"),
            font=ctk.CTkFont(size=13),
            command=self.handle_reset_search
        )
        self.btn_reset.pack(side="left", padx=(0, 8))

        self.btn_add_recipe = ctk.CTkButton(
            self.search_frame,
            text="+ Rețetă Nouă",
            width=120,
            height=38,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.open_add_recipe_modal
        )
        self.btn_add_recipe.pack(side="right")

        # Multi-facet filter bar
        self.filter_bar = ctk.CTkFrame(self.recipe_view_container, fg_color="transparent")
        self.filter_bar.pack(fill="x", pady=(0, 8))

        self.opt_filter_appliance = ctk.CTkOptionMenu(
            self.filter_bar,
            values=["Aparat: Toate", "Plită", "Cuptor", "Airfryer", "Multicooker", "Grill electric", "Fără gătire"],
            width=145,
            height=30,
            font=ctk.CTkFont(size=11),
            command=lambda _v: self._reset_page_and_load()
        )
        self.opt_filter_appliance.set("Aparat: Toate")
        self.opt_filter_appliance.pack(side="left", padx=(0, 6))

        self.opt_filter_tag = ctk.CTkOptionMenu(
            self.filter_bar,
            values=["Tag: Toate"],
            width=130,
            height=30,
            font=ctk.CTkFont(size=11),
            command=lambda _v: self._reset_page_and_load()
        )
        self.opt_filter_tag.set("Tag: Toate")
        self.opt_filter_tag.pack(side="left", padx=(0, 6))

        self.opt_filter_time = ctk.CTkOptionMenu(
            self.filter_bar,
            values=["Timp: Oricât", "≤ 15 min", "≤ 30 min", "≤ 60 min"],
            width=120,
            height=30,
            font=ctk.CTkFont(size=11),
            command=lambda _v: self._reset_page_and_load()
        )
        self.opt_filter_time.set("Timp: Oricât")
        self.opt_filter_time.pack(side="left", padx=(0, 6))

        self.opt_sort = ctk.CTkOptionMenu(
            self.filter_bar,
            values=[
                "Sortare: Cele mai noi",
                "Potrivire Profil",
                "Potrivire Cămară",
                "Top rating",
                "Cele mai apreciate",
                "Cele mai rapide",
            ],
            width=185,
            height=30,
            font=ctk.CTkFont(size=11),
            command=lambda _v: self._reset_page_and_load()
        )
        self.opt_sort.set("Sortare: Cele mai noi")
        self.opt_sort.pack(side="right")

        self.safe_only_var = ctk.BooleanVar(value=False)
        self.chk_safe_only = ctk.CTkCheckBox(
            self.filter_bar,
            text="Doar sigure",
            variable=self.safe_only_var,
            font=ctk.CTkFont(size=11, weight="bold"),
            checkbox_width=18,
            checkbox_height=18,
            command=self._reset_page_and_load,
        )
        self.chk_safe_only.pack(side="right", padx=(0, 8))

        self.author_filter_pill = ctk.CTkButton(
            self.filter_bar,
            text="",
            height=28,
            fg_color="#8e44ad",
            hover_color="#7d3c98",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.clear_author_filter
        )

        self.cards_scroll = ctk.CTkScrollableFrame(self.recipe_view_container, corner_radius=12)
        self.cards_scroll.pack(fill="both", expand=True)

        self.pagination_bar = ctk.CTkFrame(self.recipe_view_container, corner_radius=8, height=40)
        self.pagination_bar.pack(fill="x", pady=(8, 0))
        self.pagination_bar.pack_propagate(False)

        self.btn_prev_page = ctk.CTkButton(
            self.pagination_bar,
            text="◀ Înapoi",
            width=100,
            height=28,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.change_page(-1),
        )
        self.btn_prev_page.pack(side="left", padx=10, pady=6)

        self.page_info_lbl = ctk.CTkLabel(
            self.pagination_bar,
            text="Pagina 1 / 1",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.page_info_lbl.pack(side="left", expand=True)

        self.btn_next_page = ctk.CTkButton(
            self.pagination_bar,
            text="Înainte ▶",
            width=100,
            height=28,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.change_page(1),
        )
        self.btn_next_page.pack(side="right", padx=10, pady=6)

        self.ai_chat_frame = ctk.CTkFrame(self.main_content, fg_color="transparent")
        self.ai_workspace = ChatRecipeWorkspace(
            self.ai_chat_frame,
            user=self.user,
            get_preferences_fn=self.get_user_preferences,
            on_open_api_key_modal=self.open_api_key_modal,
            on_recipe_saved=self.on_ai_recipe_saved,
            on_cook_draft=lambda r: self.open_cooking_mode(r, ai_mode=False),
        )
        self.ai_workspace.pack(fill="both", expand=True)

        self.meal_plan_frame = MealPlannerView(
            self.main_content,
            user=self.user,
            get_preferences_fn=self.get_user_preferences,
            on_open_shopping=self.open_shopping_for_week,
        )
        self.pantry_shopping_frame = PantryAndShoppingView(
            self.main_content,
            user=self.user,
            get_preferences_fn=self.get_user_preferences,
            on_open_ai_session=self.open_specific_ai_session,
            on_pantry_changed=self.load_recipes,
        )

        self.update_tab_visuals()
        self.refresh_filter_facets()
        self.load_recipes()

    def get_tdee_banner_text(self):
        t = calculate_tdee_targets(self.user.get("preferences_json", "{}"))
        if t["gender"] == "Croissant":
            return (
                f"Profil Metabolic: 80% Unt, 20% Fericire | "
                f"Target Zilnic: {t['target_cals']} kcal | P: {t['protein_g']}g | C: {t['carbs_g']}g | F: {t['fat_g']}g"
            )
        return (
            f"Target Zilnic: {t['target_cals']} kcal | "
            f"P: {t['protein_g']}g | C: {t['carbs_g']}g | F: {t['fat_g']}g"
        )

    def update_tab_visuals(self):
        for tab_key, btn in self.nav_buttons.items():
            if tab_key == self.active_tab:
                btn.configure(fg_color=("#3B8ED0", "#1f6aa5"))
            else:
                btn.configure(fg_color=("gray75", "gray25"))

    def handle_logout(self):
        clear_device_session(get_device_id())
        self.master.show_auth()

    def switch_tab(self, tab_key):
        self.active_tab = tab_key
        self.update_tab_visuals()
        for frame in (
            self.recipe_view_container,
            self.ai_chat_frame,
            self.meal_plan_frame,
            self.pantry_shopping_frame,
        ):
            frame.pack_forget()

        if tab_key == "ai_chef":
            self.ai_chat_frame.pack(fill="both", expand=True)
            self.ai_workspace.refresh_sessions_and_load()
        elif tab_key == "meal_plan":
            self.meal_plan_frame.pack(fill="both", expand=True)
            self.meal_plan_frame.refresh()
        elif tab_key == "pantry_shopping":
            self.pantry_shopping_frame.pack(fill="both", expand=True)
            self.pantry_shopping_frame.refresh()
        else:
            self.recipe_view_container.pack(fill="both", expand=True)
            self.current_page = 1
            self.refresh_filter_facets()
            self.load_recipes()

    def open_shopping_for_week(self, week_start):
        self.pantry_shopping_frame.set_week(week_start)
        self.switch_tab("pantry_shopping")

    def open_specific_ai_session(self, session_id):
        self.switch_tab("ai_chef")
        self.ai_workspace.refresh_sessions_and_load(select_session_id=session_id)

    def open_schedule_modal(self, recipe):
        ScheduleRecipeModal(
            self,
            self.user,
            recipe,
            on_scheduled=lambda: self.meal_plan_frame.refresh() if self.active_tab == "meal_plan" else None,
        )

    def _reset_page_and_load(self):
        self.current_page = 1
        self.load_recipes()

    def change_page(self, delta: int):
        self.current_page = max(1, self.current_page + delta)
        self.load_recipes()

    def handle_search(self):
        self.current_search_query = self.search_entry.get().strip()
        self.current_page = 1
        self.load_recipes()

    def handle_reset_search(self):
        self.search_entry.delete(0, "end")
        self.current_search_query = ""
        self.opt_filter_appliance.set("Aparat: Toate")
        self.opt_filter_tag.set("Tag: Toate")
        self.opt_filter_time.set("Timp: Oricât")
        self.opt_sort.set("Sortare: Cele mai noi")
        self.safe_only_var.set(False)
        self.current_page = 1
        self.clear_author_filter(reload=False)
        self.load_recipes()

    def refresh_filter_facets(self):
        facets = get_community_facets(self.user["id"])
        tags = ["Tag: Toate"] + facets.get("tags", [])
        current_tag = self.opt_filter_tag.get()
        self.opt_filter_tag.configure(values=tags)
        if current_tag not in tags:
            self.opt_filter_tag.set("Tag: Toate")

        apps = ["Aparat: Toate"] + facets.get("appliances", [])
        current_app = self.opt_filter_appliance.get()
        self.opt_filter_appliance.configure(values=apps)
        if current_app not in apps:
            self.opt_filter_appliance.set("Aparat: Toate")

    def filter_by_author(self, author_id, author_name):
        self.filter_author_id = author_id
        self.filter_author_name = author_name
        self.author_filter_pill.configure(text=f"Autor: {author_name} (X)")
        self.author_filter_pill.pack(side="left", padx=(0, 6))
        self.current_page = 1
        if self.active_tab == "ai_chef":
            self.switch_tab("community")
        else:
            self.load_recipes()

    def clear_author_filter(self, reload=True):
        self.filter_author_id = None
        self.filter_author_name = ""
        self.author_filter_pill.pack_forget()
        if reload:
            self.current_page = 1
            self.load_recipes()

    def on_ai_recipe_saved(self):
        self.refresh_filter_facets()
        self.load_recipes()

    def open_profile_modal(self, target_user_id):
        def on_updated(updated_user):
            if updated_user and updated_user["id"] == self.user["id"]:
                self.user = updated_user
                self.master.current_user = updated_user
                disp = updated_user.get("display_name") or updated_user["email"].split("@")[0]
                uname = updated_user.get("username") or updated_user["email"].split("@")[0]
                self.email_display.configure(text=f"{disp}\n@{uname}")
                self.load_recipes()

        ProfileModal(
            self,
            viewer_user=self.user,
            target_user_id=target_user_id,
            on_filter_by_author=self.filter_by_author,
            on_profile_updated=on_updated,
        )

    def open_recipe_in_chat_remix(self, recipe_id):
        self.switch_tab("ai_chef")
        self.ai_workspace.start_remix_session(recipe_id)

    def load_recipes(self):
        if self.active_tab in ("ai_chef", "meal_plan", "pantry_shopping"):
            return

        for widget in self.cards_scroll.winfo_children():
            widget.destroy()

        app_val = self.opt_filter_appliance.get()
        appliance_filter = "" if app_val == "Aparat: Toate" else app_val

        tag_val = self.opt_filter_tag.get()
        tag_filter = "" if tag_val == "Tag: Toate" else tag_val

        time_val = self.opt_filter_time.get()
        max_time = None
        if "15" in time_val:
            max_time = 15
        elif "30" in time_val:
            max_time = 30
        elif "60" in time_val:
            max_time = 60

        sort_label = self.opt_sort.get()
        sort_by = "newest"
        if "rating" in sort_label.lower():
            sort_by = "top_rated"
        elif "apreciate" in sort_label.lower():
            sort_by = "most_liked"
        elif "rapide" in sort_label.lower():
            sort_by = "fastest"

        recipes = search_recipes(
            self.user["id"],
            ingredient_query=self.current_search_query,
            filter_mode=self.active_tab,
            tag=tag_filter,
            appliance=appliance_filter,
            max_time=max_time,
            author_id=self.filter_author_id,
            sort_by=sort_by,
        )

        prefs = self.get_user_preferences()
        pantry_items = list_pantry_items(self.user["id"])
        needs_full_enrich = (
            bool(self.safe_only_var.get())
            or ("cămară" in sort_label.lower() and bool(pantry_items))
            or ("profil" in sort_label.lower())
        )

        if needs_full_enrich:
            enriched_recipes = []
            for r in recipes:
                r["_profile_match"] = score_recipe_for_profile(r, prefs)
                r["_pantry_match"] = compute_pantry_match(r, pantry_items) if pantry_items else None
                r["_macros"] = estimate_recipe_macros(r)
                if self.safe_only_var.get() and not r["_profile_match"]["is_safe"]:
                    continue
                enriched_recipes.append(r)

            if "cămară" in sort_label.lower() and pantry_items:
                enriched_recipes.sort(key=lambda x: x["_pantry_match"]["match_pct"], reverse=True)
            elif "profil" in sort_label.lower():
                enriched_recipes.sort(key=lambda x: x["_profile_match"]["score"], reverse=True)

            page_recipes, self.current_page, total_pages, total_count = paginate_items(
                enriched_recipes, self.current_page, self.page_size
            )
        else:
            page_recipes, self.current_page, total_pages, total_count = paginate_items(
                recipes, self.current_page, self.page_size
            )
            for r in page_recipes:
                r["_profile_match"] = score_recipe_for_profile(r, prefs)
                r["_pantry_match"] = compute_pantry_match(r, pantry_items) if pantry_items else None
                r["_macros"] = estimate_recipe_macros(r)

        self.page_info_lbl.configure(text=f"Pagina {self.current_page} / {total_pages}  •  {total_count} rețete")
        self.btn_prev_page.configure(state="normal" if self.current_page > 1 else "disabled")
        self.btn_next_page.configure(state="normal" if self.current_page < total_pages else "disabled")

        if total_count == 0:
            if self.current_search_query:
                msg = f"Nicio rețetă găsită pentru: '{self.current_search_query}'"
            elif self.active_tab == "favorites":
                msg = "Nu ai nicio rețetă favorită încă. Apasă pe 'Adaugă favorit' pe orice rețetă!"
            elif self.active_tab == "my_recipes":
                msg = "Nu ai adăugat încă nicio rețetă proprie. Apasă pe '+ Rețetă Nouă' sau folosește AI Chef Studio!"
            elif self.active_tab == "my_drafts":
                msg = "Nu ai drafturi salvate. Generează unul în AI Chef Studio sau copiază o rețetă ca Draft!"
            else:
                msg = "Nu există rețete care să corespundă filtrelor curente."

            empty_card = ctk.CTkFrame(self.cards_scroll, corner_radius=12, height=180)
            empty_card.pack(fill="x", padx=10, pady=20)
            lbl = ctk.CTkLabel(
                empty_card,
                text=msg,
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color="gray60"
            )
            lbl.place(relx=0.5, rely=0.5, anchor="center")
            return

        for recipe in page_recipes:
            self.render_recipe_card(recipe)

        if hasattr(self.cards_scroll, "_parent_canvas"):
            self.cards_scroll._parent_canvas.yview_moveto(0.0)

    def get_user_preferences(self):
        try:
            prefs = json.loads(self.user.get("preferences_json", "{}"))
            return prefs if isinstance(prefs, dict) else {}
        except Exception:
            return {}

    def open_api_key_modal(self):
        modal = ctk.CTkToplevel(self)
        modal.title("Configurare Cheie API (Chef AI)")
        modal.geometry("540x440")
        modal.minsize(480, 400)
        modal.transient(self.winfo_toplevel())
        modal.grab_set()

        content = ctk.CTkFrame(modal, corner_radius=12)
        content.pack(fill="both", expand=True, padx=20, pady=20)

        title = ctk.CTkLabel(content, text="Configurare Cheie API AI", font=ctk.CTkFont(size=18, weight="bold"))
        title.pack(anchor="w", padx=16, pady=(16, 6))

        desc = ctk.CTkLabel(
            content,
            text="Pentru a analiza fotografii din frigider în timp real cu Google Gemini (recomandat și gratuit) "
                 "sau OpenAI, introdu cheia ta API mai jos. Dacă nu ai cheie, aplicația folosește motorul offline inteligent.",
            font=ctk.CTkFont(size=12),
            text_color="gray70",
            wraplength=460,
            justify="left"
        )
        desc.pack(anchor="w", padx=16, pady=(0, 14))

        lbl_prov = ctk.CTkLabel(content, text="Furnizor AI:", font=ctk.CTkFont(size=13, weight="bold"))
        lbl_prov.pack(anchor="w", padx=16, pady=(0, 4))

        seg_provider = ctk.CTkSegmentedButton(
            content,
            values=["Google Gemini (Gratuit)", "OpenAI"],
            height=34,
            font=ctk.CTkFont(size=12, weight="bold")
        )
        curr_key, curr_prov = get_configured_api_key()
        seg_provider.set("Google Gemini (Gratuit)" if curr_prov != "openai" else "OpenAI")
        seg_provider.pack(fill="x", padx=16, pady=(0, 14))

        lbl_key = ctk.CTkLabel(content, text="Cheie API:", font=ctk.CTkFont(size=13, weight="bold"))
        lbl_key.pack(anchor="w", padx=16, pady=(0, 4))

        entry_key = ctk.CTkEntry(content, placeholder_text="Lipește cheia API aici...", height=38, show="*")
        entry_key.pack(fill="x", padx=16, pady=(0, 6))
        if curr_key:
            entry_key.insert(0, curr_key)

        status_lbl = ctk.CTkLabel(content, text="", font=ctk.CTkFont(size=12))
        status_lbl.pack(anchor="w", padx=16, pady=(0, 10))

        def save_action():
            val = entry_key.get().strip()
            prov = "gemini" if "Gemini" in seg_provider.get() else "openai"
            save_api_credentials(prov, val)
            status_lbl.configure(text="Cheia API a fost salvată cu succes!", text_color="#2ecc71")
            self.after(1200, modal.destroy)

        btn_save = ctk.CTkButton(
            content,
            text="Salvează Cheia",
            height=38,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=save_action
        )
        btn_save.pack(fill="x", padx=16, pady=(6, 8))

        btn_close = ctk.CTkButton(
            content,
            text="Închide",
            height=34,
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            font=ctk.CTkFont(size=12),
            command=modal.destroy
        )
        btn_close.pack(fill="x", padx=16, pady=(0, 12))

    def render_recipe_card(self, recipe):
        card = ctk.CTkFrame(self.cards_scroll, corner_radius=12)
        card.pack(fill="x", padx=6, pady=8)

        top_row = ctk.CTkFrame(card, fg_color="transparent")
        top_row.pack(fill="x", padx=16, pady=(12, 4))

        title_lbl = ctk.CTkLabel(
            top_row,
            text=recipe["title"],
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w"
        )
        title_lbl.pack(side="left")

        appliance_name = recipe.get("appliance") or "Plită"
        appliance_tag = ctk.CTkLabel(
            top_row,
            text=f"  {appliance_name}  ",
            font=ctk.CTkFont(size=11, weight="bold"),
            corner_radius=6,
            fg_color=("#d0e1fd", "#1f3a5f"),
            text_color=("#1a5276", "#aed6f1")
        )
        appliance_tag.pack(side="left", padx=(10, 6))

        vis = recipe.get("visibility", "public" if recipe.get("is_public", True) else "private")
        vis_styles = {
            "public": ("  Publică  ", ("#d5f5e3", "#1e4620"), ("#1e8449", "#a9dfbf")),
            "private": ("  Privată  ", ("#fadbd8", "#4a235a"), ("#78281f", "#d7bde2")),
            "draft": ("  Draft  ", ("#fcf3cf", "#4d3e14"), ("#7d6608", "#f9e79f")),
        }
        v_text, v_fg, v_tc = vis_styles.get(vis, vis_styles["public"])
        visibility_tag = ctk.CTkLabel(
            top_row,
            text=v_text,
            font=ctk.CTkFont(size=11, weight="bold"),
            corner_radius=6,
            fg_color=v_fg,
            text_color=v_tc
        )
        visibility_tag.pack(side="left", padx=(0, 8))

        fav_active = recipe.get("is_favorite", False)
        fav_btn = ctk.CTkButton(
            top_row,
            text="Favorit (activ)" if fav_active else "Adaugă favorit",
            width=115,
            height=28,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#f39c12" if fav_active else ("gray75", "gray30"),
            hover_color="#d68910" if fav_active else ("gray65", "gray40"),
            command=lambda r=recipe: self.handle_toggle_fav(r)
        )
        fav_btn.pack(side="right")

        # Author & Remix row
        author_row = ctk.CTkFrame(card, fg_color="transparent")
        author_row.pack(fill="x", padx=16, pady=(0, 4))

        author_id = recipe.get("created_by_user_id")
        if author_id is not None:
            ctk.CTkButton(
                author_row,
                text=f"{recipe.get('author_display_name', 'Chef')} (@{recipe.get('author_username', 'chef')})",
                height=22,
                fg_color="transparent",
                hover_color=("gray82", "gray26"),
                text_color="#3B8ED0",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda uid=author_id: self.open_profile_modal(uid)
            ).pack(side="left", padx=(0, 8))
        else:
            ctk.CTkLabel(
                author_row,
                text="Colecția Clasică" if recipe.get("author_type") == "system_curated" else "Carte de Rețete",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#3B8ED0"
            ).pack(side="left", padx=(0, 8))

        if recipe.get("source_credit"):
            ctk.CTkLabel(
                author_row,
                text=f"Inspirat din {recipe['source_credit']}",
                font=ctk.CTkFont(size=10),
                text_color=("gray58", "gray50"),
            ).pack(side="right")

        if recipe.get("forked_from_title"):
            ctk.CTkLabel(
                author_row,
                text=f"Remix: {recipe['forked_from_title']}",
                font=ctk.CTkFont(size=11),
                text_color="#a9dfbf"
            ).pack(side="left", padx=(0, 8))

        prof_match = recipe.get("_profile_match")
        if prof_match:
            ctk.CTkLabel(
                author_row,
                text=prof_match["badge_text"],
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#2ecc71" if prof_match["is_safe"] else "#e74c3c"
            ).pack(side="left", padx=(0, 8))

        pantry_match = recipe.get("_pantry_match")
        if pantry_match:
            ctk.CTkLabel(
                author_row,
                text=pantry_match["badge_text"],
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#1abc9c" if pantry_match["match_pct"] >= 70 else "gray70"
            ).pack(side="left")

        meta_row = ctk.CTkFrame(card, fg_color="transparent")
        meta_row.pack(fill="x", padx=16, pady=(2, 4))

        total_time = recipe.get("total_time_min") or recipe.get("prep_time", 0)
        calories = recipe.get("calories", 0)
        servings = recipe.get("servings", 2)
        stars_text = recipe.get("stars", "☆☆☆☆☆ (Fără recenzii)")
        rev_count = recipe.get("review_count", 0)
        likes_cnt = recipe.get("likes_count", 0)
        comm_cnt = recipe.get("comment_count", 0)
        rev_label = f"{stars_text} • {rev_count}" if rev_count > 0 else "☆☆☆☆☆"
        macros = recipe.get("_macros") or {"protein_g": 0, "carbs_g": 0, "fat_g": 0}

        meta_lbl = ctk.CTkLabel(
            meta_row,
            text=(
                f"Timp: {total_time}m  |  {servings} porții  |  {calories} kcal "
                f"(P:{macros['protein_g']}g C:{macros['carbs_g']}g F:{macros['fat_g']}g)  |  "
                f"Aprecieri: {likes_cnt}  |  Comentarii: {comm_cnt}  |  {rev_label}"
            ),
            font=ctk.CTkFont(size=11),
            text_color="gray70"
        )
        meta_lbl.pack(anchor="w")

        ingr_row = ctk.CTkFrame(card, fg_color="transparent")
        ingr_row.pack(fill="x", padx=16, pady=(2, 6))

        ingr_lbl = ctk.CTkLabel(
            ingr_row,
            text=f"Ingrediente: {recipe.get('ingredients', '')}",
            font=ctk.CTkFont(size=12),
            wraplength=580,
            justify="left",
            anchor="w"
        )
        ingr_lbl.pack(anchor="w")

        if recipe.get("tags"):
            ctk.CTkLabel(
                card,
                text="Tag-uri: " + "  ".join(f"#{t}" for t in recipe["tags"]),
                font=ctk.CTkFont(size=11),
                text_color="#9b59b6"
            ).pack(anchor="w", padx=16, pady=(0, 6))

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 12))

        ctk.CTkButton(
            btn_row,
            text="Vezi Rețeta",
            width=105,
            height=30,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda r=recipe: self.open_recipe_modal(r)
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Prepară",
            width=90,
            height=30,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda r=recipe: self.open_cooking_mode(r)
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Remix Chat",
            width=95,
            height=30,
            fg_color="#8e44ad",
            hover_color="#7d3c98",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda rid=recipe["id"]: self.open_recipe_in_chat_remix(rid)
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Planifică",
            width=90,
            height=30,
            fg_color="#16a085",
            hover_color="#138d75",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda r=recipe: self.open_schedule_modal(r)
        ).pack(side="left", padx=(0, 6))

        if vis == "public":
            liked = recipe.get("is_liked", False)
            ctk.CTkButton(
                btn_row,
                text=f"Apreciază ({likes_cnt})" if not liked else f"Apreciat ({likes_cnt})",
                width=105,
                height=30,
                fg_color="#c0392b" if liked else ("gray75", "gray30"),
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda r=recipe: self.handle_toggle_like(r)
            ).pack(side="left")

        if recipe.get("created_by_user_id") == self.user["id"]:
            ctk.CTkButton(
                btn_row,
                text="Șterge",
                width=75,
                height=30,
                fg_color="#c0392b",
                hover_color="#962d22",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda r=recipe: self.handle_delete_recipe(r)
            ).pack(side="right", padx=(6, 0))

            ctk.CTkButton(
                btn_row,
                text="Editează",
                width=90,
                height=30,
                fg_color="#2980b9",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda r=recipe: self.open_edit_recipe_modal(r)
            ).pack(side="right")

    def handle_toggle_fav(self, recipe):
        new_state = toggle_favorite(self.user["id"], recipe["id"])
        recipe["is_favorite"] = new_state
        self.load_recipes()

    def handle_toggle_like(self, recipe):
        toggle_like(self.user["id"], recipe["id"])
        self.load_recipes()

    def handle_delete_recipe(self, recipe):
        confirm = messagebox.askyesno(
            "Confirmare ștergere",
            f"Sigur vrei să ștergi rețeta „{recipe['title']}”?\nAcțiunea este ireversibilă."
        )
        if not confirm:
            return

        if delete_recipe(self.user["id"], recipe["id"], allow_public_owner_delete=True):
            self.refresh_filter_facets()
            self.load_recipes()
        else:
            messagebox.showerror("Eroare", "Această rețetă nu poate fi ștearsă.")

    def open_recipe_modal(self, recipe):
        open_recipe_detail_modal(self, recipe, StarRatingFrame)

    def open_cooking_mode(self, recipe, ai_mode=False):
        CookingModeModal(self, recipe, ai_mode=ai_mode)

    def open_add_recipe_modal(self):
        RecipeEditorModal(
            self,
            self.user,
            existing_recipe=None,
            on_saved=lambda: [self.refresh_filter_facets(), self.load_recipes()],
        )

    def open_edit_recipe_modal(self, recipe):
        RecipeEditorModal(
            self,
            self.user,
            existing_recipe=recipe,
            on_saved=lambda: [self.refresh_filter_facets(), self.load_recipes()],
        )

class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Organizator de retete")
        self.geometry("1180x740")
        self.minsize(1040, 640)
        self.current_user = None
        self.current_frame = None

        # Populăm automat catalogul clasic (1.125 rețete) din recipes_jamila_seed.json la prima pornire
        seed_jamila_catalog()

        # Verificăm dacă există o sesiune salvată pentru acest laptop
        remembered_user = get_user_by_device_session(get_device_id())
        if remembered_user:
            if remembered_user["onboarding_completed"] == 0:
                self.show_questionnaire(remembered_user)
            else:
                self.show_dashboard(remembered_user)
        else:
            self.show_auth()

    def switch_frame(self, frame_class, *args, **kwargs):
        if self.current_frame is not None:
            self.current_frame.destroy()
        self.current_frame = frame_class(self, *args, **kwargs)
        self.current_frame.pack(fill="both", expand=True)

    def show_auth(self):
        self.current_user = None
        self.switch_frame(AuthFrame)

    def show_questionnaire(self, user):
        self.current_user = user
        self.switch_frame(QuestionnaireFrame, user=user)

    def show_dashboard(self, user):
        self.current_user = user
        self.switch_frame(DashboardFrame, user=user)

if __name__ == "__main__":
    app = App()
    app.mainloop()

    #git test fix
