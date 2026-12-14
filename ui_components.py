from __future__ import annotations

import os
import queue
import threading
from datetime import date, timedelta
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

from ai_service import ChatToRecipeService
from database import (
    ChatState,
    DraftDiff,
    IngredientItem,
    RecipeDraftV2,
    RecipeStep,
    VALID_MEAL_SLOTS,
    add_comment,
    add_manual_shopping_item,
    add_meal_plan_entry,
    add_or_update_review,
    clear_week_meal_plan,
    create_recipe_v2,
    delete_chat_session,
    delete_comment,
    delete_pantry_item,
    delete_shopping_item,
    fork_recipe_to_draft,
    get_chat_session,
    get_or_create_active_session,
    get_public_profile,
    get_recipe_comments,
    get_recipe_rating_stats,
    get_recipe_reviews,
    get_session_messages,
    get_week_meal_plan,
    list_chat_sessions,
    list_pantry_items,
    list_shopping_items,
    move_checked_to_pantry,
    parse_ingredient_line,
    publish_recipe,
    remove_meal_plan_entry,
    search_recipes,
    toggle_like,
    toggle_shopping_item,
    unpublish_recipe,
    update_recipe_v2,
    update_user_profile,
    upsert_pantry_item,
)
from planner import (
    DAY_NAMES_RO,
    SLOT_LABELS_RO,
    auto_generate_week_plan,
    build_anti_waste_chat_session,
    classify_ingredient_category,
    estimate_recipe_macros,
    format_shopping_list_markdown,
    get_daily_nutrition_summary,
    get_week_monday,
    rebuild_shopping_list_for_week,
    score_recipe_for_profile,
)


# ==============================================================================
# 1. COMMUNITY MODALS (PROFILES, STRUCTURED EDITOR, RECIPE DETAILS)
# ==============================================================================


class ProfileModal(ctk.CTkToplevel):
    """Public profile viewer and self-profile editor."""

    def __init__(
        self,
        master,
        viewer_user: dict,
        target_user_id: int,
        on_filter_by_author=None,
        on_profile_updated=None,
    ):
        super().__init__(master)
        self.viewer_user = viewer_user
        self.target_user_id = target_user_id
        self.on_filter_by_author = on_filter_by_author
        self.on_profile_updated = on_profile_updated
        self.is_self = viewer_user["id"] == target_user_id

        self.title("Profil Bucătar")
        self.geometry("480x520")
        self.minsize(420, 460)
        self.transient(master.winfo_toplevel())
        self.grab_set()

        profile = get_public_profile(target_user_id)
        if not profile:
            ctk.CTkLabel(self, text="Profilul nu a fost găsit.", font=ctk.CTkFont(size=14)).pack(pady=40)
            return

        content = ctk.CTkScrollableFrame(self, corner_radius=12)
        content.pack(fill="both", expand=True, padx=18, pady=18)

        header = ctk.CTkFrame(content, corner_radius=10, fg_color=("#eaeef5", "#242830"))
        header.pack(fill="x", pady=(0, 14))

        badge = ctk.CTkLabel(
            header,
            text=(profile["display_name"][:2] or "CH").upper(),
            width=54,
            height=54,
            corner_radius=27,
            fg_color=profile.get("avatar_color") or "#3B8ED0",
            text_color="white",
            font=ctk.CTkFont(size=18, weight="bold"),
        )
        badge.pack(side="left", padx=14, pady=14)

        info_col = ctk.CTkFrame(header, fg_color="transparent")
        info_col.pack(side="left", fill="x", expand=True, pady=12)

        ctk.CTkLabel(
            info_col,
            text=profile["display_name"],
            font=ctk.CTkFont(size=18, weight="bold"),
            anchor="w",
        ).pack(anchor="w")

        ctk.CTkLabel(
            info_col,
            text=f"@{profile['username']}",
            font=ctk.CTkFont(size=12),
            text_color="#3B8ED0",
            anchor="w",
        ).pack(anchor="w")

        stats_lbl = ctk.CTkLabel(
            content,
            text=(
                f"{profile['public_recipes_count']} rețete publice   |   "
                f"{profile['total_likes_received']} aprecieri   |   "
                f"Rating: {profile['avg_rating_received']} ({profile['reviews_received']} recenzii)"
            ),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#2ecc71",
        )
        stats_lbl.pack(anchor="w", pady=(0, 12))

        if profile["bio"]:
            ctk.CTkLabel(
                content,
                text=profile["bio"],
                font=ctk.CTkFont(size=13),
                wraplength=400,
                justify="left",
                anchor="w",
            ).pack(anchor="w", pady=(0, 14))

        if self.on_filter_by_author:
            ctk.CTkButton(
                content,
                text=f"Vezi rețetele publice ale lui {profile['display_name']}",
                height=36,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda: [
                    self.destroy(),
                    self.on_filter_by_author(target_user_id, profile["display_name"]),
                ],
            ).pack(fill="x", pady=(0, 14))

        if self.is_self:
            edit_card = ctk.CTkFrame(content, corner_radius=10, fg_color=("#f0f0f0", "#282b30"))
            edit_card.pack(fill="x", pady=(4, 10))

            ctk.CTkLabel(
                edit_card,
                text="Editează Profilul Tău",
                font=ctk.CTkFont(size=14, weight="bold"),
            ).pack(anchor="w", padx=14, pady=(12, 8))

            ctk.CTkLabel(edit_card, text="Nume afișat", font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=14)
            entry_disp = ctk.CTkEntry(edit_card, height=34)
            entry_disp.insert(0, profile["display_name"])
            entry_disp.pack(fill="x", padx=14, pady=(2, 8))

            ctk.CTkLabel(edit_card, text="Username (@)", font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=14)
            entry_user = ctk.CTkEntry(edit_card, height=34)
            entry_user.insert(0, profile["username"])
            entry_user.pack(fill="x", padx=14, pady=(2, 8))

            ctk.CTkLabel(edit_card, text="Bio culinar", font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=14)
            box_bio = ctk.CTkTextbox(edit_card, height=70, wrap="word")
            box_bio.insert("1.0", profile["bio"])
            box_bio.pack(fill="x", padx=14, pady=(2, 8))

            status_lbl = ctk.CTkLabel(edit_card, text="", font=ctk.CTkFont(size=12))
            status_lbl.pack(anchor="w", padx=14)

            def save_profile_action():
                ok, res = update_user_profile(
                    self.viewer_user["id"],
                    entry_disp.get(),
                    entry_user.get(),
                    box_bio.get("1.0", "end"),
                )
                if ok:
                    status_lbl.configure(text="Profil actualizat!", text_color="#2ecc71")
                    if self.on_profile_updated:
                        self.on_profile_updated(res)
                    self.after(900, self.destroy)
                else:
                    status_lbl.configure(text=str(res), text_color="#e74c3c")

            ctk.CTkButton(
                edit_card,
                text="Salvează Profil",
                height=36,
                fg_color="#27ae60",
                hover_color="#219653",
                font=ctk.CTkFont(size=13, weight="bold"),
                command=save_profile_action,
            ).pack(fill="x", padx=14, pady=(6, 14))


class RecipeEditorModal(ctk.CTkToplevel):
    """Create or edit a structured RecipeDraftV2."""

    def __init__(self, master, user: dict, existing_recipe: dict | None = None, on_saved=None):
        super().__init__(master)
        self.user = user
        self.existing_recipe = existing_recipe
        self.on_saved = on_saved

        is_edit = existing_recipe is not None
        self.title("Editează Rețetă" if is_edit else "Adaugă Rețetă Nouă")
        self.geometry("620x700")
        self.minsize(540, 560)
        self.transient(master.winfo_toplevel())
        self.grab_set()

        draft = RecipeDraftV2.from_legacy_recipe(existing_recipe) if existing_recipe else None

        content = ctk.CTkScrollableFrame(self, corner_radius=12)
        content.pack(fill="both", expand=True, padx=18, pady=18)

        ctk.CTkLabel(
            content,
            text="Editează Rețeta" if is_edit else "Creare Rețetă Structurată",
            font=ctk.CTkFont(size=18, weight="bold"),
        ).pack(anchor="w", pady=(0, 12))

        ctk.CTkLabel(content, text="Titlu rețetă *", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w")
        entry_title = ctk.CTkEntry(content, placeholder_text="ex: Paste cremoase cu pui", height=36)
        if draft:
            entry_title.insert(0, draft.title)
        entry_title.pack(fill="x", pady=(2, 8))

        ctk.CTkLabel(content, text="Scurtă descriere", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w")
        entry_summary = ctk.CTkEntry(content, placeholder_text="ex: Rețetă rapidă și bogată în proteine", height=34)
        if draft and draft.summary:
            entry_summary.insert(0, draft.summary)
        entry_summary.pack(fill="x", pady=(2, 8))

        row_meta = ctk.CTkFrame(content, fg_color="transparent")
        row_meta.pack(fill="x", pady=(0, 8))
        row_meta.grid_columnconfigure((0, 1, 2, 3), weight=1)

        def _grid_field(col, label, val):
            ctk.CTkLabel(row_meta, text=label, font=ctk.CTkFont(size=12, weight="bold")).grid(row=0, column=col, padx=4, sticky="w")
            e = ctk.CTkEntry(row_meta, height=34)
            e.insert(0, str(val))
            e.grid(row=1, column=col, padx=4, sticky="ew")
            return e

        entry_servings = _grid_field(0, "Porții", draft.servings if draft else 2)
        entry_prep = _grid_field(1, "Pregătire (min)", draft.prep_time_min if draft else 10)
        entry_cook = _grid_field(2, "Gătire (min)", draft.cook_time_min if draft else 15)
        entry_cals = _grid_field(3, "Calorii/porție", draft.calories_per_serving if draft else 400)

        row_app = ctk.CTkFrame(content, fg_color="transparent")
        row_app.pack(fill="x", pady=(0, 8))
        row_app.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkLabel(row_app, text="Aparat principal", font=ctk.CTkFont(size=12, weight="bold")).grid(row=0, column=0, padx=4, sticky="w")
        appliances = ["Plită", "Cuptor", "Airfryer", "Cuptor cu microunde", "Multicooker", "Grill electric", "Fără gătire"]
        opt_app = ctk.CTkOptionMenu(row_app, values=appliances, height=34)
        current_app = draft.appliance if draft and draft.appliance in appliances else "Plită"
        opt_app.set(current_app)
        opt_app.grid(row=1, column=0, padx=4, sticky="ew")

        ctk.CTkLabel(row_app, text="Tag-uri (separate prin virgulă)", font=ctk.CTkFont(size=12, weight="bold")).grid(row=0, column=1, padx=4, sticky="w")
        entry_tags = ctk.CTkEntry(row_app, placeholder_text="ex: rapid, high-protein, cina", height=34)
        if draft and draft.tags:
            entry_tags.insert(0, ", ".join(draft.tags))
        entry_tags.grid(row=1, column=1, padx=4, sticky="ew")

        ctk.CTkLabel(
            content,
            text="Ingrediente (câte unul pe linie, ex: '300 g piept de pui') *",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(anchor="w")
        box_ingr = ctk.CTkTextbox(content, height=115, font=ctk.CTkFont(size=12), wrap="word")
        if draft:
            box_ingr.insert("1.0", "\n".join(i.format_display() for i in draft.ingredients))
        box_ingr.pack(fill="x", pady=(2, 8))

        ctk.CTkLabel(
            content,
            text="Pași de preparare (câte un pas pe linie) *",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(anchor="w")
        box_steps = ctk.CTkTextbox(content, height=120, font=ctk.CTkFont(size=12), wrap="word")
        if draft:
            box_steps.insert("1.0", "\n".join(st.instruction for st in draft.steps))
        box_steps.pack(fill="x", pady=(2, 8))

        ctk.CTkLabel(content, text="Vizibilitate", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w")
        vis_map = {
            "Draft (ciornă)": "draft",
            "Privată (doar eu)": "private",
            "Publică (comunitate)": "public",
        }
        rev_vis_map = {v: k for k, v in vis_map.items()}
        seg_vis = ctk.CTkSegmentedButton(content, values=list(vis_map.keys()), height=34)
        seg_vis.set(rev_vis_map.get(draft.visibility if draft else "private", "Privată (doar eu)"))
        seg_vis.pack(fill="x", pady=(2, 8))

        status_lbl = ctk.CTkLabel(content, text="", font=ctk.CTkFont(size=12), text_color="#e74c3c", wraplength=540)
        status_lbl.pack(anchor="w", pady=(0, 6))

        def save_action():
            ing_lines = [ln.strip() for ln in box_ingr.get("1.0", "end").splitlines() if ln.strip()]
            step_lines = [ln.strip() for ln in box_steps.get("1.0", "end").splitlines() if ln.strip()]

            try:
                servings_val = int(entry_servings.get().strip() or 2)
                prep_val = int(entry_prep.get().strip() or 0)
                cook_val = int(entry_cook.get().strip() or 0)
                cals_val = int(entry_cals.get().strip() or 0)
            except ValueError:
                status_lbl.configure(text="Porțiile, timpii și caloriile trebuie să fie numere întregi.")
                return

            new_draft = RecipeDraftV2(
                title=entry_title.get().strip(),
                summary=entry_summary.get().strip(),
                servings=servings_val,
                prep_time_min=prep_val,
                cook_time_min=cook_val,
                calories_per_serving=cals_val,
                appliance=opt_app.get(),
                ingredients=[parse_ingredient_line(ln) for ln in ing_lines if parse_ingredient_line(ln).name],
                steps=[RecipeStep(idx, ln) for idx, ln in enumerate(step_lines, start=1)],
                tags=[t.strip().lower() for t in entry_tags.get().split(",") if t.strip()],
                dietary_flags=draft.dietary_flags if draft else [],
                visibility=vis_map[seg_vis.get()],
                forked_from_recipe_id=draft.forked_from_recipe_id if draft else None,
            )

            if is_edit:
                ok, errs = update_recipe_v2(self.user["id"], existing_recipe["id"], new_draft)
                if not ok:
                    status_lbl.configure(text="\n".join(errs))
                    return
            else:
                ok, res = create_recipe_v2(self.user["id"], new_draft)
                if not ok:
                    status_lbl.configure(text="\n".join(res))  # type: ignore[arg-type]
                    return

            self.destroy()
            if self.on_saved:
                self.on_saved()

        ctk.CTkButton(
            content,
            text="Salvează Modificările" if is_edit else "Salvează Rețeta",
            height=40,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=14, weight="bold"),
            command=save_action,
        ).pack(fill="x", pady=(4, 8))


def open_recipe_detail_modal(
    dashboard,
    recipe: dict,
    star_rating_cls,
):
    """Open detailed community recipe modal with likes, comments, reviews, fork/remix, and edit."""
    modal = ctk.CTkToplevel(dashboard)
    modal.title(recipe["title"])
    modal.geometry("660x760")
    modal.minsize(560, 600)
    modal.transient(dashboard.winfo_toplevel())
    modal.grab_set()

    content = ctk.CTkScrollableFrame(modal, corner_radius=12)
    content.pack(fill="both", expand=True, padx=18, pady=18)

    ctk.CTkLabel(
        content,
        text=recipe["title"],
        font=ctk.CTkFont(size=20, weight="bold"),
        wraplength=580,
        justify="left",
    ).pack(anchor="w", pady=(2, 4))

    attr_row = ctk.CTkFrame(content, fg_color="transparent")
    attr_row.pack(fill="x", pady=(0, 6))

    author_id = recipe.get("created_by_user_id")
    author_label_text = f"{recipe.get('author_display_name', 'Chef')} (@{recipe.get('author_username', 'chef')})"
    if author_id is not None:
        ctk.CTkButton(
            attr_row,
            text=author_label_text,
            height=26,
            fg_color=("gray82", "#2b3240"),
            hover_color=("gray72", "#384152"),
            text_color=("black", "white"),
            font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda: dashboard.open_profile_modal(author_id),
        ).pack(side="left", padx=(0, 8))
    else:
        ctk.CTkLabel(
            attr_row,
            text="Colecția Clasică" if recipe.get("author_type") == "system_curated" else "Rețetă oficială Carte de Rețete",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#3B8ED0",
        ).pack(side="left", padx=(0, 8))

    if recipe.get("forked_from_title"):
        ctk.CTkLabel(
            attr_row,
            text=f"Remix după: {recipe['forked_from_title']}",
            font=ctk.CTkFont(size=11),
            text_color="#a9dfbf",
        ).pack(side="left")

    if recipe.get("source_credit"):
        ctk.CTkLabel(
            attr_row,
            text=f"Inspirat din {recipe['source_credit']}",
            font=ctk.CTkFont(size=10),
            text_color=("gray58", "gray50"),
        ).pack(side="right")

    stats_lbl = ctk.CTkLabel(
        content,
        text="",
        font=ctk.CTkFont(size=13, weight="bold"),
        text_color="#f1c40f",
        anchor="w",
    )
    stats_lbl.pack(anchor="w", pady=(0, 4))

    if recipe.get("summary"):
        ctk.CTkLabel(
            content,
            text=recipe["summary"],
            font=ctk.CTkFont(size=12, slant="italic"),
            text_color="gray75",
            wraplength=580,
            justify="left",
        ).pack(anchor="w", pady=(0, 6))

    appliance = recipe.get("appliance") or "Plită"
    total_time = recipe.get("total_time_min") or recipe.get("prep_time", 0)
    servings = recipe.get("servings", 2)
    calories = recipe.get("calories", 0)
    macros = estimate_recipe_macros(recipe)
    prof = score_recipe_for_profile(recipe, dashboard.get_user_preferences())
    ctk.CTkLabel(
        content,
        text=(
            f"{appliance}  |  {servings} porții  |  {total_time} min  |  "
            f"{calories} kcal (P:{macros['protein_g']}g C:{macros['carbs_g']}g F:{macros['fat_g']}g)"
        ),
        font=ctk.CTkFont(size=12, weight="bold"),
        text_color="#3B8ED0",
    ).pack(anchor="w", pady=(0, 4))

    ctk.CTkLabel(
        content,
        text=prof["badge_text"] + (f" ({', '.join(prof['reasons'][:2])})" if prof["reasons"] else ""),
        font=ctk.CTkFont(size=11, weight="bold"),
        text_color="#2ecc71" if prof["is_safe"] else "#e74c3c",
    ).pack(anchor="w", pady=(0, 6))

    if recipe.get("tags"):
        ctk.CTkLabel(
            content,
            text="Tag-uri: " + "  ".join(f"#{t}" for t in recipe["tags"]),
            font=ctk.CTkFont(size=11),
            text_color="#9b59b6",
        ).pack(anchor="w", pady=(0, 10))

    action_bar = ctk.CTkFrame(content, fg_color="transparent")
    action_bar.pack(fill="x", pady=(0, 12))

    is_owner = recipe.get("created_by_user_id") == dashboard.user["id"]
    vis = recipe.get("visibility", "public")

    if vis == "public":
        like_state = {"liked": recipe.get("is_liked", False), "count": recipe.get("likes_count", 0)}
        btn_like = ctk.CTkButton(
            action_bar,
            text=f"{'Apreciat' if like_state['liked'] else 'Apreciază'} ({like_state['count']})",
            height=32,
            width=135,
            fg_color="#c0392b" if like_state["liked"] else ("gray75", "gray30"),
            font=ctk.CTkFont(size=12, weight="bold"),
        )

        def on_like():
            liked, cnt = toggle_like(dashboard.user["id"], recipe["id"])
            like_state["liked"] = liked
            like_state["count"] = cnt
            btn_like.configure(
                text=f"{'Apreciat' if liked else 'Apreciază'} ({cnt})",
                fg_color="#c0392b" if liked else ("gray75", "gray30"),
            )
            dashboard.load_recipes()

        btn_like.configure(command=on_like)
        btn_like.pack(side="left", padx=(0, 6))

    ctk.CTkButton(
        action_bar,
        text="Remixează în Chat AI",
        height=32,
        fg_color="#8e44ad",
        hover_color="#7d3c98",
        font=ctk.CTkFont(size=12, weight="bold"),
        command=lambda: [modal.destroy(), dashboard.open_recipe_in_chat_remix(recipe["id"])],
    ).pack(side="left", padx=(0, 6))

    def on_fork_copy():
        ok, res = fork_recipe_to_draft(dashboard.user["id"], recipe["id"], visibility="draft")
        if ok:
            messagebox.showinfo("Remix creat", "Rețeta a fost copiată în Drafturile tale!")
            dashboard.load_recipes()
        else:
            messagebox.showerror("Eroare", str(res))

    ctk.CTkButton(
        action_bar,
        text="Copiază ca Draft",
        height=32,
        fg_color=("gray75", "gray30"),
        font=ctk.CTkFont(size=12),
        command=on_fork_copy,
    ).pack(side="left", padx=(0, 6))

    ctk.CTkButton(
        action_bar,
        text="Planifică",
        height=32,
        fg_color="#16a085",
        hover_color="#138d75",
        font=ctk.CTkFont(size=12, weight="bold"),
        command=lambda: [modal.destroy(), dashboard.open_schedule_modal(recipe)],
    ).pack(side="left", padx=(0, 6))

    if is_owner:
        ctk.CTkButton(
            action_bar,
            text="Editează",
            height=32,
            fg_color="#2980b9",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: [modal.destroy(), dashboard.open_edit_recipe_modal(recipe)],
        ).pack(side="right")

    ctk.CTkLabel(content, text="Ingrediente necesare:", font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", pady=(2, 4))
    draft_v2 = RecipeDraftV2.from_legacy_recipe(recipe)
    ingr_text = "\n".join(f"• {item.format_display()}" for item in draft_v2.ingredients)
    ctk.CTkLabel(content, text=ingr_text, font=ctk.CTkFont(size=13), justify="left", anchor="w", wraplength=580).pack(
        anchor="w", padx=10, pady=(0, 12)
    )

    ctk.CTkLabel(content, text="Mod de preparare:", font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", pady=(0, 4))
    instructions_box = ctk.CTkTextbox(content, height=140, font=ctk.CTkFont(size=13), wrap="word")
    instructions_box.insert("1.0", draft_v2.to_legacy_instructions())
    instructions_box.configure(state="disabled")
    instructions_box.pack(fill="x", pady=(0, 12))

    cook_buttons_frame = ctk.CTkFrame(content, fg_color="transparent")
    cook_buttons_frame.pack(fill="x", pady=(0, 14))

    ctk.CTkButton(
        cook_buttons_frame,
        text="Preparare Normală (Pas cu Pas)",
        height=38,
        fg_color="#27ae60",
        hover_color="#219653",
        font=ctk.CTkFont(size=13, weight="bold"),
        command=lambda: [modal.destroy(), dashboard.open_cooking_mode(recipe, ai_mode=False)],
    ).pack(side="left", fill="x", expand=True, padx=(0, 6))

    ctk.CTkButton(
        cook_buttons_frame,
        text="Adaptează la Electrocasnice",
        height=38,
        fg_color="#8e44ad",
        hover_color="#7d3c98",
        font=ctk.CTkFont(size=13, weight="bold"),
        command=lambda: [modal.destroy(), dashboard.open_cooking_mode(recipe, ai_mode=True)],
    ).pack(side="right", fill="x", expand=True, padx=(6, 0))

    if vis == "public":
        comments_card = ctk.CTkFrame(content, corner_radius=10, fg_color=("#eaeaea", "#26292e"))
        comments_card.pack(fill="x", pady=(0, 14))

        ctk.CTkLabel(
            comments_card,
            text="Discuții și Note ale Comunității",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(anchor="w", padx=14, pady=(10, 6))

        comment_entry = ctk.CTkEntry(
            comments_card,
            placeholder_text="Adaugă un sfat, o substituție sau o întrebare...",
            height=34,
        )
        comment_entry.pack(fill="x", padx=14, pady=(0, 6))

        comment_status = ctk.CTkLabel(comments_card, text="", font=ctk.CTkFont(size=11))
        comment_status.pack(anchor="w", padx=14)

        comments_list = ctk.CTkFrame(comments_card, fg_color="transparent")
        comments_list.pack(fill="x", padx=14, pady=(4, 10))

        def refresh_comments():
            for w in comments_list.winfo_children():
                w.destroy()
            items = get_recipe_comments(recipe["id"])
            if not items:
                ctk.CTkLabel(
                    comments_list,
                    text="Niciun comentariu încă. Împărtășește cum ți-a ieșit!",
                    font=ctk.CTkFont(size=12),
                    text_color="gray60",
                ).pack(anchor="w", pady=4)
                return
            for c in items:
                c_card = ctk.CTkFrame(comments_list, corner_radius=8, fg_color=("#f7f7f7", "#1f2226"))
                c_card.pack(fill="x", pady=3)
                top = ctk.CTkFrame(c_card, fg_color="transparent")
                top.pack(fill="x", padx=10, pady=(6, 2))
                ctk.CTkLabel(
                    top,
                    text=f"{c['author_display_name']} (@{c['author_username']})",
                    font=ctk.CTkFont(size=11, weight="bold"),
                    text_color="#3B8ED0",
                ).pack(side="left")
                if c["user_id"] == dashboard.user["id"]:
                    ctk.CTkButton(
                        top,
                        text="X",
                        width=28,
                        height=22,
                        fg_color="transparent",
                        hover_color="#962d22",
                        command=lambda cid=c["id"]: [delete_comment(dashboard.user["id"], cid), refresh_comments(), dashboard.load_recipes()],
                    ).pack(side="right")
                ctk.CTkLabel(
                    c_card,
                    text=c["body"],
                    font=ctk.CTkFont(size=12),
                    wraplength=530,
                    justify="left",
                    anchor="w",
                ).pack(anchor="w", padx=10, pady=(0, 6))

        def post_comment_action():
            ok, res = add_comment(dashboard.user["id"], recipe["id"], comment_entry.get())
            if ok:
                comment_entry.delete(0, "end")
                comment_status.configure(text="Comentariu adăugat!", text_color="#2ecc71")
                refresh_comments()
                dashboard.load_recipes()
            else:
                comment_status.configure(text=str(res), text_color="#e74c3c")

        ctk.CTkButton(
            comments_card,
            text="Postează Comentariu",
            height=30,
            width=150,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=post_comment_action,
        ).pack(anchor="e", padx=14, pady=(0, 6))
        refresh_comments()

    review_form_card = ctk.CTkFrame(content, corner_radius=10, fg_color=("#eaeaea", "#2b2d30"))
    review_form_card.pack(fill="x", pady=(0, 12))

    ctk.CTkLabel(
        review_form_card,
        text="Evaluare cu stele:",
        font=ctk.CTkFont(size=14, weight="bold"),
    ).pack(anchor="w", padx=14, pady=(10, 4))

    star_selector = star_rating_cls(review_form_card, initial_rating=5)
    star_selector.pack(anchor="w", padx=10, pady=(0, 6))

    comment_box = ctk.CTkTextbox(review_form_card, height=60, font=ctk.CTkFont(size=12), wrap="word")
    comment_box.pack(fill="x", padx=14, pady=(0, 6))

    review_status_lbl = ctk.CTkLabel(review_form_card, text="", font=ctk.CTkFont(size=12))
    review_status_lbl.pack(anchor="w", padx=14)

    reviews_container = ctk.CTkFrame(content, fg_color="transparent")
    reviews_container.pack(fill="x", pady=(0, 10))

    def refresh_reviews():
        stats = get_recipe_rating_stats(recipe["id"])
        if stats["count"] > 0:
            stats_lbl.configure(text=f"{stats['stars']}  ({stats['count']} recenzii)")
        else:
            stats_lbl.configure(text="☆☆☆☆☆  (Nicio recenzie încă)")

        for w in reviews_container.winfo_children():
            w.destroy()
        reviews = get_recipe_reviews(recipe["id"])
        for rev in reviews:
            item_card = ctk.CTkFrame(reviews_container, corner_radius=8, fg_color=("#f2f2f2", "#26282b"))
            item_card.pack(fill="x", pady=3)
            top_rev = ctk.CTkFrame(item_card, fg_color="transparent")
            top_rev.pack(fill="x", padx=12, pady=(6, 2))
            ctk.CTkLabel(top_rev, text=rev["author"], font=ctk.CTkFont(size=12, weight="bold")).pack(side="left")
            ctk.CTkLabel(top_rev, text=rev["stars"], font=ctk.CTkFont(size=12, weight="bold"), text_color="#f1c40f").pack(side="right")
            if rev["comment"]:
                ctk.CTkLabel(item_card, text=rev["comment"], font=ctk.CTkFont(size=12), wraplength=520, justify="left").pack(
                    anchor="w", padx=12, pady=(0, 6)
                )

    def submit_review_action():
        ok, msg = add_or_update_review(
            dashboard.user["id"],
            recipe["id"],
            star_selector.get_rating(),
            comment_box.get("1.0", "end").strip(),
        )
        if ok:
            review_status_lbl.configure(text=msg, text_color="#2ecc71")
            comment_box.delete("1.0", "end")
            refresh_reviews()
            dashboard.load_recipes()
        else:
            review_status_lbl.configure(text=msg, text_color="#e74c3c")

    ctk.CTkButton(
        review_form_card,
        text="Trimite Review",
        height=32,
        fg_color="#27ae60",
        hover_color="#219653",
        font=ctk.CTkFont(size=12, weight="bold"),
        command=submit_review_action,
    ).pack(anchor="e", padx=14, pady=(4, 10))
    refresh_reviews()

    ctk.CTkButton(content, text="Închide", height=36, font=ctk.CTkFont(size=13, weight="bold"), command=modal.destroy).pack(
        fill="x", pady=(4, 6)
    )


# ==============================================================================
# 2. CHAT-TO-RECIPE STUDIO WORKSPACE
# ==============================================================================


class ChatRecipeWorkspace(ctk.CTkFrame):
    """Split-pane Chat-to-Recipe Studio: Conversational Loop (left) + Live Recipe Draft & Diff (right)."""

    def __init__(
        self,
        master,
        user: dict,
        get_preferences_fn,
        on_open_api_key_modal,
        on_recipe_saved=None,
        on_cook_draft=None,
    ):
        super().__init__(master, fg_color="transparent")
        self.user = user
        self.get_preferences_fn = get_preferences_fn
        self.on_open_api_key_modal = on_open_api_key_modal
        self.on_recipe_saved = on_recipe_saved
        self.on_cook_draft = on_cook_draft

        self.service = ChatToRecipeService()
        self.active_session_id: str | None = None
        self.session_map: dict[str, str] = {}
        self.pending_image_path: str | None = None
        self.thumb_image = None
        self.is_thinking = False
        self._response_queue: queue.Queue = queue.Queue()

        self._build_ui()
        self.refresh_sessions_and_load()

    def _build_ui(self):
        header_card = ctk.CTkFrame(self, corner_radius=10, fg_color=("#e6edf5", "#1c2430"))
        header_card.pack(fill="x", pady=(0, 8))

        h_left = ctk.CTkFrame(header_card, fg_color="transparent")
        h_left.pack(side="left", padx=12, pady=8)

        ctk.CTkLabel(
            h_left,
            text="Chat-to-Recipe Studio",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(anchor="w")

        self.state_badge = ctk.CTkLabel(
            h_left,
            text="Stare: EMPTY",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#3B8ED0",
        )
        self.state_badge.pack(anchor="w")

        h_right = ctk.CTkFrame(header_card, fg_color="transparent")
        h_right.pack(side="right", padx=12, pady=8)

        self.session_selector = ctk.CTkOptionMenu(
            h_right,
            values=["Conversație curentă"],
            width=190,
            height=30,
            command=self._on_session_selected,
        )
        self.session_selector.pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            h_right,
            text="+ Chat Nou",
            width=90,
            height=30,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.start_new_session,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            h_right,
            text="Cheie API",
            width=90,
            height=30,
            fg_color=("gray75", "gray30"),
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.on_open_api_key_modal,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            h_right,
            text="Șterge",
            width=58,
            height=30,
            fg_color="#c0392b",
            hover_color="#962d22",
            command=self.delete_current_session,
        ).pack(side="left")

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=11)
        body.grid_columnconfigure(1, weight=10)
        body.grid_rowconfigure(0, weight=1)

        left_pane = ctk.CTkFrame(body, corner_radius=12)
        left_pane.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        self.chat_scroll = ctk.CTkScrollableFrame(left_pane, corner_radius=10)
        self.chat_scroll.pack(fill="both", expand=True, padx=8, pady=(8, 6))

        bottom_box = ctk.CTkFrame(left_pane, fg_color="transparent")
        bottom_box.pack(fill="x", padx=8, pady=(0, 8))

        self.preview_bar = ctk.CTkFrame(bottom_box, corner_radius=8, fg_color=("#e0e0e0", "#282a2e"))
        self.preview_thumb_lbl = ctk.CTkLabel(self.preview_bar, text="")
        self.preview_thumb_lbl.pack(side="left", padx=6, pady=4)
        self.preview_name_lbl = ctk.CTkLabel(self.preview_bar, text="", font=ctk.CTkFont(size=11, weight="bold"))
        self.preview_name_lbl.pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            self.preview_bar,
            text="✕",
            width=26,
            height=24,
            fg_color="#c0392b",
            command=self.clear_pending_image,
        ).pack(side="right", padx=6)

        chips_frame = ctk.CTkFrame(bottom_box, fg_color="transparent")
        chips_frame.pack(fill="x", pady=(0, 4))
        for label, prompt in [
            ("Idei 20 min", "Propune-mi o rețetă rapidă de 20 de minute"),
            ("4 porții", "Scalează rețeta la 4 porții"),
            ("Mai picant", "Fă rețeta mai picantă"),
            ("Airfryer", "Adaptează rețeta pentru Airfryer"),
        ]:
            ctk.CTkButton(
                chips_frame,
                text=label,
                height=24,
                font=ctk.CTkFont(size=11),
                fg_color=("gray80", "gray25"),
                command=lambda p=prompt: self._insert_quick_prompt(p),
            ).pack(side="left", padx=(0, 4))

        input_row = ctk.CTkFrame(bottom_box, fg_color="transparent")
        input_row.pack(fill="x")

        ctk.CTkButton(
            input_row,
            text="Poză",
            width=52,
            height=38,
            fg_color="#27ae60",
            hover_color="#219653",
            command=self.pick_image,
        ).pack(side="left", padx=(0, 6))

        self.input_entry = ctk.CTkEntry(
            input_row,
            placeholder_text="Scrie ingrediente, modificări sau lipește un link (TikTok, Instagram, YouTube, blog)...",
            height=38,
            font=ctk.CTkFont(size=12),
        )
        self.input_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.input_entry.bind("<Return>", lambda _e: self.send_message())

        self.btn_send = ctk.CTkButton(
            input_row,
            text="Trimite",
            width=80,
            height=38,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.send_message,
        )
        self.btn_send.pack(side="right")

        self.chat_status_lbl = ctk.CTkLabel(bottom_box, text="", font=ctk.CTkFont(size=11), text_color="#3B8ED0")
        self.chat_status_lbl.pack(anchor="w", pady=(2, 0))

        right_pane = ctk.CTkFrame(body, corner_radius=12)
        right_pane.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        draft_hdr = ctk.CTkFrame(right_pane, fg_color="transparent")
        draft_hdr.pack(fill="x", padx=10, pady=(10, 4))
        ctk.CTkLabel(
            draft_hdr,
            text="Live Recipe Draft",
            font=ctk.CTkFont(size=15, weight="bold"),
        ).pack(side="left")

        self.btn_undo = ctk.CTkButton(
            draft_hdr,
            text="Undo",
            width=72,
            height=26,
            fg_color=("gray75", "gray30"),
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.undo_last_change,
        )
        self.btn_undo.pack(side="right")

        self.quick_app_menu = ctk.CTkOptionMenu(
            draft_hdr,
            values=self._build_quick_appliance_choices(),
            width=165,
            height=26,
            font=ctk.CTkFont(size=11),
            command=self._on_quick_adapt_appliance,
        )
        self.quick_app_menu.set("Adaptează aparat...")
        self.quick_app_menu.pack(side="right", padx=(0, 6))

        self.alerts_box = ctk.CTkLabel(
            right_pane,
            text="",
            font=ctk.CTkFont(size=11),
            text_color="#f39c12",
            wraplength=360,
            justify="left",
            anchor="w",
        )
        self.alerts_box.pack(fill="x", padx=10)

        self.diff_box = ctk.CTkTextbox(
            right_pane,
            height=64,
            font=ctk.CTkFont(size=11),
            fg_color=("#eef5ee", "#1b2620"),
            wrap="word",
        )
        self.diff_box.pack(fill="x", padx=10, pady=(2, 6))
        self.diff_box.configure(state="disabled")

        self.draft_scroll = ctk.CTkScrollableFrame(right_pane, corner_radius=8)
        self.draft_scroll.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        ctk.CTkLabel(self.draft_scroll, text="Titlu", font=ctk.CTkFont(size=11, weight="bold")).pack(anchor="w")
        self.d_title = ctk.CTkEntry(self.draft_scroll, height=30)
        self.d_title.pack(fill="x", pady=(1, 6))

        meta_grid = ctk.CTkFrame(self.draft_scroll, fg_color="transparent")
        meta_grid.pack(fill="x", pady=(0, 6))
        meta_grid.grid_columnconfigure((0, 1, 2, 3), weight=1)

        def _mini(col, lbl):
            ctk.CTkLabel(meta_grid, text=lbl, font=ctk.CTkFont(size=10, weight="bold")).grid(row=0, column=col, padx=2, sticky="w")
            e = ctk.CTkEntry(meta_grid, height=28)
            e.grid(row=1, column=col, padx=2, sticky="ew")
            return e

        self.d_servings = _mini(0, "Porții")
        self.d_prep = _mini(1, "Prep (m)")
        self.d_cook = _mini(2, "Gătire (m)")
        self.d_cals = _mini(3, "Kcal")

        row_app = ctk.CTkFrame(self.draft_scroll, fg_color="transparent")
        row_app.pack(fill="x", pady=(0, 6))
        row_app.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(row_app, text="Aparat", font=ctk.CTkFont(size=10, weight="bold")).grid(row=0, column=0, padx=2, sticky="w")
        self.d_appliance = ctk.CTkEntry(row_app, height=28)
        self.d_appliance.grid(row=1, column=0, padx=2, sticky="ew")
        ctk.CTkLabel(row_app, text="Tag-uri", font=ctk.CTkFont(size=10, weight="bold")).grid(row=0, column=1, padx=2, sticky="w")
        self.d_tags = ctk.CTkEntry(row_app, height=28)
        self.d_tags.grid(row=1, column=1, padx=2, sticky="ew")

        ctk.CTkLabel(self.draft_scroll, text="Ingrediente (câte 1 pe linie)", font=ctk.CTkFont(size=11, weight="bold")).pack(anchor="w")
        self.d_ingredients = ctk.CTkTextbox(self.draft_scroll, height=110, font=ctk.CTkFont(size=12), wrap="word")
        self.d_ingredients.pack(fill="x", pady=(1, 6))

        ctk.CTkLabel(self.draft_scroll, text="Pași de preparare (câte 1 pe linie)", font=ctk.CTkFont(size=11, weight="bold")).pack(anchor="w")
        self.d_steps = ctk.CTkTextbox(self.draft_scroll, height=110, font=ctk.CTkFont(size=12), wrap="word")
        self.d_steps.pack(fill="x", pady=(1, 6))

        act_row1 = ctk.CTkFrame(right_pane, fg_color="transparent")
        act_row1.pack(fill="x", padx=10, pady=(0, 4))
        ctk.CTkButton(
            act_row1,
            text="Sync Editări",
            height=28,
            fg_color=("gray75", "gray30"),
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.sync_manual_edits,
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ctk.CTkButton(
            act_row1,
            text="Mod Gătire",
            height=28,
            fg_color="#8e44ad",
            hover_color="#7d3c98",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.cook_current_draft,
        ).pack(side="right", fill="x", expand=True, padx=(4, 0))

        act_row2 = ctk.CTkFrame(right_pane, fg_color="transparent")
        act_row2.pack(fill="x", padx=10, pady=(0, 10))
        ctk.CTkButton(
            act_row2,
            text="Draft",
            height=32,
            fg_color=("gray70", "gray35"),
            font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda: self.save_draft("draft"),
        ).pack(side="left", fill="x", expand=True, padx=(0, 3))
        ctk.CTkButton(
            act_row2,
            text="Privată",
            height=32,
            fg_color="#2980b9",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda: self.save_draft("private"),
        ).pack(side="left", fill="x", expand=True, padx=3)
        ctk.CTkButton(
            act_row2,
            text="Publică",
            height=32,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda: self.save_draft("public"),
        ).pack(side="right", fill="x", expand=True, padx=(3, 0))

    def refresh_sessions_and_load(self, select_session_id: str | None = None):
        sessions = list_chat_sessions(self.user["id"])
        if not sessions:
            sess = get_or_create_active_session(self.user["id"])
            sessions = [sess]

        self.session_map = {}
        labels = []
        for s in sessions:
            label = f"{s['title'][:24]} ({s['id'][:4]})"
            self.session_map[label] = s["id"]
            labels.append(label)

        self.session_selector.configure(values=labels)

        target_id = select_session_id or self.active_session_id or sessions[0]["id"]
        chosen_label = next((lbl for lbl, sid in self.session_map.items() if sid == target_id), labels[0])
        self.active_session_id = self.session_map[chosen_label]
        self.session_selector.set(chosen_label)
        self.render_active_session()

    def _on_session_selected(self, label: str):
        sid = self.session_map.get(label)
        if sid:
            self.active_session_id = sid
            self.render_active_session()

    def start_new_session(self):
        sess = self.service.start_session(self.user["id"])
        self.refresh_sessions_and_load(select_session_id=sess["id"])

    def start_remix_session(self, source_recipe_id: int):
        sess = self.service.start_session(self.user["id"], source_recipe_id=source_recipe_id)
        self.refresh_sessions_and_load(select_session_id=sess["id"])

    def delete_current_session(self):
        if not self.active_session_id:
            return
        if messagebox.askyesno("Șterge Sesiune", "Ștergi această conversație și draft-ul ei?"):
            delete_chat_session(self.active_session_id, self.user["id"])
            self.active_session_id = None
            self.refresh_sessions_and_load()

    def _insert_quick_prompt(self, text: str):
        self.input_entry.delete(0, "end")
        self.input_entry.insert(0, text)
        self.input_entry.focus()

    def pick_image(self):
        fpath = filedialog.askopenfilename(
            title="Selectează fotografie cu frigiderul / ingredientele",
            filetypes=[("Fișiere Imagine", "*.jpg;*.jpeg;*.png;*.webp")],
        )
        if fpath:
            self.pending_image_path = fpath
            fname = os.path.basename(fpath)
            try:
                with Image.open(fpath) as pil_img:
                    thumb = pil_img.copy()
                    thumb.thumbnail((40, 40))
                    self.thumb_image = ctk.CTkImage(light_image=thumb, dark_image=thumb, size=(40, 40))
                    self.preview_thumb_lbl.configure(image=self.thumb_image, text="")
            except Exception:
                self.preview_thumb_lbl.configure(image=None, text="IMG")
            self.preview_name_lbl.configure(text=fname)
            self.preview_bar.pack(fill="x", pady=(0, 4))

    def clear_pending_image(self):
        self.pending_image_path = None
        self.thumb_image = None
        self.preview_bar.pack_forget()

    def render_active_session(self):
        if not self.active_session_id:
            return
        sess = get_chat_session(self.active_session_id, self.user["id"])
        if not sess:
            return

        self.state_badge.configure(text=f"Stare: {sess['state']}")
        self._render_messages(get_session_messages(self.active_session_id, self.user["id"]))
        self._render_draft_panel(
            sess.get("draft"),
            sess.get("diff"),
            sess.get("open_questions", []),
            sess.get("warnings", []),
        )

    def _append_message_bubble(self, role: str, text: str, img_path: str | None = None):
        row = ctk.CTkFrame(self.chat_scroll, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=4)

        if role == "user":
            bubble = ctk.CTkFrame(row, corner_radius=10, fg_color=("#3B8ED0", "#1f6aa5"))
            bubble.pack(side="right", padx=(40, 0))
            if img_path and os.path.exists(img_path):
                try:
                    with Image.open(img_path) as u_img:
                        cp = u_img.copy()
                        cp.thumbnail((160, 120))
                        ctk_img = ctk.CTkImage(light_image=cp, dark_image=cp, size=(cp.width, cp.height))
                        lbl_i = ctk.CTkLabel(bubble, image=ctk_img, text="")
                        lbl_i.image = ctk_img
                        lbl_i.pack(padx=10, pady=(8, 2), anchor="e")
                except Exception:
                    pass
            ctk.CTkLabel(
                bubble, text=text, font=ctk.CTkFont(size=12), text_color="white", wraplength=340, justify="left"
            ).pack(padx=12, pady=8)
        else:
            bubble = ctk.CTkFrame(row, corner_radius=10, fg_color=("#f0f2f5", "#24272c"))
            bubble.pack(side="left", padx=(0, 40))
            tag_txt = "Chef AI" if role == "assistant" else "Sistem"
            ctk.CTkLabel(bubble, text=tag_txt, font=ctk.CTkFont(size=11, weight="bold"), text_color="#2ecc71").pack(
                anchor="w", padx=12, pady=(6, 2)
            )
            ctk.CTkLabel(bubble, text=text, font=ctk.CTkFont(size=12), wraplength=360, justify="left").pack(
                padx=12, pady=(0, 8), anchor="w"
            )
        return row

    def _scroll_chat_to_bottom(self):
        try:
            self.chat_scroll.update_idletasks()
            if hasattr(self.chat_scroll, "_parent_canvas"):
                canvas = self.chat_scroll._parent_canvas
                bbox = canvas.bbox("all")
                if bbox:
                    canvas.configure(scrollregion=bbox)
                canvas.yview_moveto(1.0)
        except Exception:
            pass

    def _render_messages(self, messages: list[dict]):
        for w in self.chat_scroll.winfo_children():
            w.destroy()

        if not messages:
            card = ctk.CTkFrame(self.chat_scroll, corner_radius=10, fg_color=("#f0f4f9", "#20252d"))
            card.pack(fill="x", padx=8, pady=12)
            ctk.CTkLabel(
                card,
                text="Spune-mi ce vrei să gătim!\n\nPoți începe cu ingrediente ('am pui, usturoi și roșii'), poți încărca o poză cu frigiderul, sau poți cere ajustări ('la 6 porții', 'fără lactate', 'la Airfryer'). Draft-ul structurat se actualizează automat în dreapta.",
                font=ctk.CTkFont(size=12),
                justify="left",
                wraplength=390,
            ).pack(anchor="w", padx=14, pady=14)
            self._scroll_chat_to_bottom()
            return

        for msg in messages:
            self._append_message_bubble(msg["role"], msg["text"], msg.get("image_path"))

        self._scroll_chat_to_bottom()
        self.after(40, self._scroll_chat_to_bottom)

    def _render_draft_panel(self, draft: RecipeDraftV2 | None, diff: DraftDiff | None, open_questions: list[str], warnings: list[str]):
        alerts: list[str] = []
        for w in warnings:
            alerts.append(f"Avertisment: {w}")
        for q in open_questions:
            alerts.append(f"Întrebare: {q}")
        self.alerts_box.configure(text="\n".join(alerts))

        self.diff_box.configure(state="normal")
        self.diff_box.delete("1.0", "end")
        if diff and diff.has_changes:
            self.diff_box.insert("1.0", "Modificări recente:\n" + "\n".join(diff.summary_lines()))
        elif draft:
            self.diff_box.insert("1.0", "Draft curent sincronizat. Cere ajustări în chat sau editează direct câmpurile.")
        else:
            self.diff_box.insert("1.0", "Niciun draft încă. Pornește o idee în chat!")
        self.diff_box.configure(state="disabled")

        for widget in (self.d_title, self.d_servings, self.d_prep, self.d_cook, self.d_cals, self.d_appliance, self.d_tags):
            widget.delete(0, "end")
        self.d_ingredients.delete("1.0", "end")
        self.d_steps.delete("1.0", "end")

        if draft:
            self.d_title.insert(0, draft.title)
            self.d_servings.insert(0, str(draft.servings))
            self.d_prep.insert(0, str(draft.prep_time_min))
            self.d_cook.insert(0, str(draft.cook_time_min))
            self.d_cals.insert(0, str(draft.calories_per_serving))
            self.d_appliance.insert(0, draft.appliance)
            self.d_tags.insert(0, ", ".join(draft.tags))
            self.d_ingredients.insert("1.0", "\n".join(i.format_display() for i in draft.ingredients))
            self.d_steps.insert("1.0", "\n".join(st.instruction for st in draft.steps))

    def _collect_draft_from_inputs(self) -> RecipeDraftV2 | None:
        title = self.d_title.get().strip()
        ing_lines = [ln.strip() for ln in self.d_ingredients.get("1.0", "end").splitlines() if ln.strip()]
        step_lines = [ln.strip() for ln in self.d_steps.get("1.0", "end").splitlines() if ln.strip()]
        if not title and not ing_lines and not step_lines:
            return None

        def _int_or(val, default):
            try:
                return int(val.strip())
            except Exception:
                return default

        return RecipeDraftV2(
            title=title or "Rețetă Chef AI",
            servings=max(1, _int_or(self.d_servings.get(), 2)),
            prep_time_min=max(0, _int_or(self.d_prep.get(), 0)),
            cook_time_min=max(0, _int_or(self.d_cook.get(), 0)),
            calories_per_serving=max(0, _int_or(self.d_cals.get(), 0)),
            appliance=self.d_appliance.get().strip() or "Plită",
            ingredients=[parse_ingredient_line(ln) for ln in ing_lines if parse_ingredient_line(ln).name],
            steps=[RecipeStep(idx, ln) for idx, ln in enumerate(step_lines, start=1)],
            tags=[t.strip().lower() for t in self.d_tags.get().split(",") if t.strip()],
        )

    def sync_manual_edits(self):
        if not self.active_session_id:
            return
        edited = self._collect_draft_from_inputs()
        if edited is None:
            messagebox.showwarning("Draft gol", "Completează cel puțin titlul, un ingredient și un pas.")
            return
        ok, res = self.service.apply_manual_draft_edit(self.user["id"], self.active_session_id, edited)
        if not ok:
            messagebox.showerror("Validare Draft", "\n".join(res))  # type: ignore[arg-type]
            return
        self.chat_status_lbl.configure(text="Modificările manuale au fost sincronizate cu Chat-ul!")
        self.refresh_sessions_and_load(select_session_id=self.active_session_id)

    def undo_last_change(self):
        if not self.active_session_id:
            return
        ok, res = self.service.undo_last_draft_change(self.user["id"], self.active_session_id)
        if not ok:
            messagebox.showinfo("Undo", str(res))
            return
        self.render_active_session()

    def cook_current_draft(self):
        draft = self._collect_draft_from_inputs()
        if not draft or not draft.steps:
            messagebox.showinfo("Draft incomplet", "Generează sau completează o rețetă înainte de a porni modul de gătire.")
            return
        if self.on_cook_draft:
            recipe_dict = {
                "title": draft.title,
                "appliance": draft.appliance,
                "prep_time": draft.total_time_min(),
                "instructions": draft.to_legacy_instructions(),
                "ingredients": draft.to_legacy_ingredients_csv(),
            }
            self.on_cook_draft(recipe_dict)

    def save_draft(self, visibility: str):
        if not self.active_session_id:
            return
        edited = self._collect_draft_from_inputs()
        if edited is not None:
            ok_sync, errs = self.service.apply_manual_draft_edit(self.user["id"], self.active_session_id, edited)
            if not ok_sync:
                messagebox.showerror("Validare Draft", "\n".join(errs))  # type: ignore[arg-type]
                return

        ok, res = self.service.save_session_draft_as_recipe(
            self.user["id"], self.active_session_id, visibility=visibility
        )
        if not ok:
            messagebox.showerror("Nu se poate salva", "\n".join(res))  # type: ignore[arg-type]
            return

        label = {"draft": "Draft", "private": "Rețetă Privată", "public": "Rețetă Publicată în Comunitate"}[visibility]
        messagebox.showinfo("Salvat!", f"Salvat cu succes ca: {label}.")
        self.refresh_sessions_and_load(select_session_id=self.active_session_id)
        if self.on_recipe_saved:
            self.on_recipe_saved()

    def _build_quick_appliance_choices(self) -> list[str]:
        prefs = self.get_preferences_fn() or {}
        choices = ["Adaptează aparat..."]
        seen: set[str] = set()
        for item in prefs.get("appliances", []) or []:
            if isinstance(item, dict) and item.get("name"):
                name = str(item["name"]).strip()
                model = str(item.get("model") or "").strip()
                lbl = f"{name} ({model})" if model else name
                if name.lower() not in seen:
                    seen.add(name.lower())
                    choices.append(lbl)
            elif isinstance(item, str) and item.strip():
                if item.strip().lower() not in seen:
                    seen.add(item.strip().lower())
                    choices.append(item.strip())
        for fallback_app in ("Airfryer", "Cuptor clasic", "Plită (Gaz / Inducție)", "Multicooker / Instant Pot", "Cuptor cu microunde"):
            if fallback_app.lower() not in seen:
                choices.append(fallback_app)
        return choices

    def _on_quick_adapt_appliance(self, label: str):
        if not label or label == "Adaptează aparat...":
            return
        self.quick_app_menu.set("Adaptează aparat...")
        prompt = (
            f"Adaptează rețeta curentă pentru {label}. "
            "Rescrie doar pașii termici cu temperatura și timpul potrivit acestui aparat/model și păstrează pașii de pregătire la rece neschimbați."
        )
        self.input_entry.delete(0, "end")
        self.input_entry.insert(0, prompt)
        self.send_message()

    def send_message(self):
        if self.is_thinking or not self.active_session_id:
            return
        text = self.input_entry.get().strip()
        img_path = self.pending_image_path
        if not text and not img_path:
            return

        edited = self._collect_draft_from_inputs()
        if edited is not None:
            self.service.apply_manual_draft_edit(self.user["id"], self.active_session_id, edited)

        self.is_thinking = True
        self.btn_send.configure(state="disabled")
        status_msg = (
            "Chef AI extrage conținutul din link și construiește rețeta..."
            if ("http://" in text.lower() or "https://" in text.lower())
            else "Chef AI procesează și actualizează draft-ul..."
        )
        self.chat_status_lbl.configure(text=status_msg, text_color="#3B8ED0")
        self.input_entry.delete(0, "end")
        self.clear_pending_image()

        sid = self.active_session_id
        display_text = text or "Fotografie atașată pentru analiză."

        # Render existing messages + user's newly sent message immediately (optimistic UI)
        existing_msgs = get_session_messages(sid, self.user["id"])
        for w in self.chat_scroll.winfo_children():
            w.destroy()
        for m in existing_msgs:
            self._append_message_bubble(m["role"], m["text"], m.get("image_path"))
        self._append_message_bubble("user", display_text, img_path)
        self._append_message_bubble("assistant", status_msg)
        self._scroll_chat_to_bottom()

        prefs_snapshot = self.get_preferences_fn()

        def worker():
            turn_res = None
            err_text = None
            try:
                turn_res = self.service.process_user_message(
                    user_id=self.user["id"],
                    session_id=sid,
                    user_text=text,
                    image_path=img_path,
                    user_preferences=prefs_snapshot,
                )
            except Exception as exc:
                err_text = str(exc)
            finally:
                self._response_queue.put((sid, turn_res, err_text))

        threading.Thread(target=worker, daemon=True).start()
        self.after(80, self._poll_worker_queue)

    def _poll_worker_queue(self):
        if not self.winfo_exists():
            return
        try:
            sid, turn_res, err_text = self._response_queue.get_nowait()
        except queue.Empty:
            if self.is_thinking:
                self.after(80, self._poll_worker_queue)
            return

        self.is_thinking = False
        self.btn_send.configure(state="normal")
        if err_text:
            self.chat_status_lbl.configure(text=f"Eroare: {err_text}", text_color="#e74c3c")
        elif turn_res and turn_res.used_fallback:
            detail = (turn_res.error_detail or "cheie API lipsă sau indisponibilă")[:110]
            self.chat_status_lbl.configure(
                text=f"Gemini indisponibil ({detail}) — verifică Cheie API",
                text_color="#f39c12",
            )
        elif turn_res:
            self.chat_status_lbl.configure(
                text="Răspuns verificat cu Gemini AI + catalog intern",
                text_color="#2ecc71",
            )
        else:
            self.chat_status_lbl.configure(text="")
        self.refresh_sessions_and_load(select_session_id=sid)


# ==============================================================================
# 3. MEAL PLANNER, VIRTUAL PANTRY & SHOPPING LIST VIEWS
# ==============================================================================


class ScheduleRecipeModal(ctk.CTkToplevel):
    """Quick 2-click modal to schedule any recipe into a weekly meal slot."""

    def __init__(self, master, user: dict, recipe: dict, on_scheduled=None):
        super().__init__(master)
        self.user = user
        self.recipe = recipe
        self.on_scheduled = on_scheduled

        self.title("Planifică Rețetă")
        self.geometry("420x360")
        self.minsize(380, 320)
        self.transient(master.winfo_toplevel())
        self.grab_set()

        box = ctk.CTkFrame(self, corner_radius=12)
        box.pack(fill="both", expand=True, padx=18, pady=18)

        ctk.CTkLabel(
            box,
            text=f"Planifică: {recipe['title']}",
            font=ctk.CTkFont(size=15, weight="bold"),
            wraplength=360,
        ).pack(anchor="w", padx=14, pady=(14, 12))

        ctk.CTkLabel(box, text="Ziua săptămânii", font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=14)
        opt_day = ctk.CTkOptionMenu(box, values=DAY_NAMES_RO, height=34)
        opt_day.set(DAY_NAMES_RO[date.today().weekday()])
        opt_day.pack(fill="x", padx=14, pady=(2, 10))

        ctk.CTkLabel(box, text="Masa zilei", font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=14)
        slot_labels = list(SLOT_LABELS_RO.values())
        rev_slots = {v: k for k, v in SLOT_LABELS_RO.items()}
        opt_slot = ctk.CTkOptionMenu(box, values=slot_labels, height=34)
        opt_slot.set(SLOT_LABELS_RO["lunch"])
        opt_slot.pack(fill="x", padx=14, pady=(2, 10))

        ctk.CTkLabel(box, text="Număr porții planificate", font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=14)
        entry_serv = ctk.CTkEntry(box, height=34)
        entry_serv.insert(0, "1")
        entry_serv.pack(fill="x", padx=14, pady=(2, 14))

        def confirm():
            try:
                serv_val = max(1, int(entry_serv.get().strip() or 1))
            except ValueError:
                messagebox.showerror("Eroare", "Porțiile trebuie să fie un număr întreg.")
                return
            day_idx = DAY_NAMES_RO.index(opt_day.get())
            slot_key = rev_slots[opt_slot.get()]
            week_start = get_week_monday()
            add_meal_plan_entry(
                self.user["id"],
                week_start,
                day_idx,
                slot_key,
                recipe["id"],
                servings_planned=serv_val,
            )
            self.destroy()
            if self.on_scheduled:
                self.on_scheduled()

        ctk.CTkButton(
            box,
            text="Adaugă în Plan",
            height=38,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=confirm,
        ).pack(fill="x", padx=14, pady=(0, 12))


class MealPlannerView(ctk.CTkFrame):
    """7-day weekly meal planner with live TDEE comparison and auto-fill."""

    def __init__(self, master, user: dict, get_preferences_fn, on_open_shopping=None, on_open_recipe=None):
        super().__init__(master, fg_color="transparent")
        self.user = user
        self.get_preferences_fn = get_preferences_fn
        self.on_open_shopping = on_open_shopping
        self.on_open_recipe = on_open_recipe
        self.week_offset = 0

        self._build_ui()
        self.refresh()

    def _current_week_start(self) -> str:
        return get_week_monday(offset_weeks=self.week_offset)

    def _build_ui(self):
        header = ctk.CTkFrame(self, corner_radius=10, fg_color=("#e6edf5", "#1c2430"))
        header.pack(fill="x", pady=(0, 10))

        left = ctk.CTkFrame(header, fg_color="transparent")
        left.pack(side="left", padx=12, pady=8)

        ctk.CTkLabel(
            left,
            text="Planificator Săptămânal de Mese",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(anchor="w")

        nav_row = ctk.CTkFrame(left, fg_color="transparent")
        nav_row.pack(anchor="w", pady=(4, 0))
        ctk.CTkButton(nav_row, text="◀", width=32, height=26, command=lambda: self._shift_week(-1)).pack(side="left", padx=(0, 6))
        self.week_lbl = ctk.CTkLabel(nav_row, text="", font=ctk.CTkFont(size=12, weight="bold"), text_color="#3B8ED0")
        self.week_lbl.pack(side="left", padx=4)
        ctk.CTkButton(nav_row, text="▶", width=32, height=26, command=lambda: self._shift_week(1)).pack(side="left", padx=(6, 0))

        right = ctk.CTkFrame(header, fg_color="transparent")
        right.pack(side="right", padx=12, pady=8)

        ctk.CTkButton(
            right,
            text="Generează Plan Auto",
            height=34,
            fg_color="#8e44ad",
            hover_color="#7d3c98",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.auto_fill_week,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            right,
            text="Generează Cumpărături",
            height=34,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.generate_shopping,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            right,
            text="Golește",
            width=80,
            height=34,
            fg_color="#c0392b",
            hover_color="#962d22",
            font=ctk.CTkFont(size=12),
            command=self.clear_week,
        ).pack(side="left")

        self.days_scroll = ctk.CTkScrollableFrame(self, corner_radius=12)
        self.days_scroll.pack(fill="both", expand=True)

    def _shift_week(self, delta: int):
        self.week_offset += delta
        self.refresh()

    def auto_fill_week(self):
        ok, res = auto_generate_week_plan(
            self.user["id"],
            self._current_week_start(),
            user_preferences=self.get_preferences_fn(),
            overwrite=True,
        )
        if not ok:
            messagebox.showwarning("Plan Auto", str(res))
            return
        self.refresh()
        messagebox.showinfo("Plan Generat", f"Au fost planificate {res} mese compatibile cu profilul tău!")

    def generate_shopping(self):
        week = self._current_week_start()
        items = rebuild_shopping_list_for_week(self.user["id"], week, deduct_pantry=True)
        messagebox.showinfo(
            "Listă Actualizată",
            f"Lista de cumpărături pentru {week} conține {len(items)} articole (după scăderea cămării).",
        )
        if self.on_open_shopping:
            self.on_open_shopping(week)

    def clear_week(self):
        if messagebox.askyesno("Confirmare", "Golești toate mesele din această săptămână?"):
            clear_week_meal_plan(self.user["id"], self._current_week_start())
            self.refresh()

    def _open_pick_recipe_for_slot(self, day_idx: int, slot_key: str):
        modal = ctk.CTkToplevel(self)
        modal.title(f"Adaugă masă — {DAY_NAMES_RO[day_idx]} ({SLOT_LABELS_RO[slot_key]})")
        modal.geometry("460x480")
        modal.transient(self.winfo_toplevel())
        modal.grab_set()

        recipes = search_recipes(self.user["id"], filter_mode="all")
        scroll = ctk.CTkScrollableFrame(modal, corner_radius=10)
        scroll.pack(fill="both", expand=True, padx=14, pady=14)

        for r in recipes[:100]:
            row = ctk.CTkFrame(scroll, corner_radius=8)
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(
                row,
                text=f"{r['title']} ({r.get('calories', 0)} kcal • {r.get('total_time_min', 0)}m)",
                font=ctk.CTkFont(size=12, weight="bold"),
                anchor="w",
            ).pack(side="left", padx=10, pady=8)
            ctk.CTkButton(
                row,
                text="+ Alege",
                width=70,
                height=26,
                fg_color="#27ae60",
                command=lambda rid=r["id"]: [
                    add_meal_plan_entry(self.user["id"], self._current_week_start(), day_idx, slot_key, rid, 1),
                    modal.destroy(),
                    self.refresh(),
                ],
            ).pack(side="right", padx=8, pady=6)

    def refresh(self):
        week = self._current_week_start()
        end_d = (date.fromisoformat(week) + timedelta(days=6)).isoformat()
        self.week_lbl.configure(text=f"Săptămâna: {week} → {end_d}")

        for w in self.days_scroll.winfo_children():
            w.destroy()

        entries = get_week_meal_plan(self.user["id"], week)
        summary = get_daily_nutrition_summary(entries, self.get_preferences_fn())

        for day_idx, day_name in enumerate(DAY_NAMES_RO):
            day_date = (date.fromisoformat(week) + timedelta(days=day_idx)).isoformat()
            day_stats = summary[day_idx]

            card = ctk.CTkFrame(self.days_scroll, corner_radius=10)
            card.pack(fill="x", padx=8, pady=6)

            top = ctk.CTkFrame(card, fg_color="transparent")
            top.pack(fill="x", padx=14, pady=(10, 4))

            ctk.CTkLabel(
                top,
                text=f"{day_name} ({day_date})",
                font=ctk.CTkFont(size=14, weight="bold"),
            ).pack(side="left")

            status_colors = {
                "empty": "gray65",
                "on_target": "#2ecc71",
                "under": "#f39c12",
                "over": "#e74c3c",
            }
            ctk.CTkLabel(
                top,
                text=(
                    f"{day_stats['calories']} / {day_stats['target_cals']} kcal   |   "
                    f"P: {day_stats['protein_g']}g  C: {day_stats['carbs_g']}g  F: {day_stats['fat_g']}g"
                ),
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=status_colors.get(day_stats["status"], "gray70"),
            ).pack(side="right")

            bar = ctk.CTkProgressBar(card, height=6)
            bar.set(min(1.0, day_stats["calories"] / max(1, day_stats["target_cals"])))
            bar.configure(progress_color=status_colors.get(day_stats["status"], "#3B8ED0"))
            bar.pack(fill="x", padx=14, pady=(0, 8))

            day_entries = [e for e in entries if e["day_of_week"] == day_idx]
            for slot_key in VALID_MEAL_SLOTS:
                slot_entries = [e for e in day_entries if e["meal_slot"] == slot_key]
                slot_row = ctk.CTkFrame(card, fg_color="transparent")
                slot_row.pack(fill="x", padx=14, pady=2)

                ctk.CTkLabel(
                    slot_row,
                    text=SLOT_LABELS_RO[slot_key],
                    width=115,
                    anchor="w",
                    font=ctk.CTkFont(size=12, weight="bold"),
                    text_color="gray75",
                ).pack(side="left")

                if slot_entries:
                    for ent in slot_entries:
                        pill = ctk.CTkFrame(slot_row, corner_radius=6, fg_color=("#e6edf5", "#242b36"))
                        pill.pack(side="left", padx=(0, 6), pady=2)
                        ctk.CTkLabel(
                            pill,
                            text=f"{ent['recipe_title']} ({ent['servings_planned']}x • {ent['recipe_calories'] * ent['servings_planned']} kcal)",
                            font=ctk.CTkFont(size=11),
                        ).pack(side="left", padx=(8, 4), pady=3)
                        ctk.CTkButton(
                            pill,
                            text="✕",
                            width=22,
                            height=22,
                            fg_color="transparent",
                            hover_color="#962d22",
                            command=lambda eid=ent["id"]: [remove_meal_plan_entry(self.user["id"], eid), self.refresh()],
                        ).pack(side="right", padx=(0, 4))

                ctk.CTkButton(
                    slot_row,
                    text="+",
                    width=28,
                    height=24,
                    fg_color=("gray75", "gray30"),
                    command=lambda d=day_idx, s=slot_key: self._open_pick_recipe_for_slot(d, s),
                ).pack(side="right")

            ctk.CTkFrame(card, height=6, fg_color="transparent").pack()


class PantryAndShoppingView(ctk.CTkFrame):
    """Split-pane Virtual Pantry (Fridge/Expiring + Anti-Waste AI) and Consolidated Shopping List."""

    def __init__(self, master, user: dict, get_preferences_fn, on_open_ai_session=None, on_pantry_changed=None):
        super().__init__(master, fg_color="transparent")
        self.user = user
        self.get_preferences_fn = get_preferences_fn
        self.on_open_ai_session = on_open_ai_session
        self.on_pantry_changed = on_pantry_changed
        self.week_start = get_week_monday()
        self.deduct_pantry_var = ctk.BooleanVar(value=True)

        self._build_ui()
        self.refresh()

    def set_week(self, week_start: str):
        self.week_start = week_start
        self.refresh()

    def _build_ui(self):
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        pantry_pane = ctk.CTkFrame(body, corner_radius=12)
        pantry_pane.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        p_hdr = ctk.CTkFrame(pantry_pane, fg_color="transparent")
        p_hdr.pack(fill="x", padx=12, pady=(12, 6))
        ctk.CTkLabel(p_hdr, text="Cămara & Frigiderul Meu", font=ctk.CTkFont(size=15, weight="bold")).pack(side="left")

        ctk.CTkButton(
            p_hdr,
            text="Gătește ce expiră",
            height=30,
            fg_color="#8e44ad",
            hover_color="#7d3c98",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.rescue_expiring_in_ai,
        ).pack(side="right")

        p_form = ctk.CTkFrame(pantry_pane, corner_radius=8, fg_color=("#ececec", "#25282e"))
        p_form.pack(fill="x", padx=12, pady=(0, 8))

        row1 = ctk.CTkFrame(p_form, fg_color="transparent")
        row1.pack(fill="x", padx=8, pady=(8, 4))
        self.p_name = ctk.CTkEntry(row1, placeholder_text="Ingredient (ex: piept de pui)", height=32)
        self.p_name.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.p_qty = ctk.CTkEntry(row1, placeholder_text="Cant.", width=65, height=32)
        self.p_qty.pack(side="left", padx=4)
        self.p_unit = ctk.CTkEntry(row1, placeholder_text="Unit (g/buc)", width=80, height=32)
        self.p_unit.pack(side="left", padx=(4, 0))

        row2 = ctk.CTkFrame(p_form, fg_color="transparent")
        row2.pack(fill="x", padx=8, pady=(0, 8))
        self.p_exp = ctk.CTkEntry(row2, placeholder_text="Expiră (YYYY-MM-DD, opțional)", height=30)
        self.p_exp.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(
            row2,
            text="+ Adaugă în Cămară",
            height=30,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.add_pantry_item,
        ).pack(side="right")

        self.pantry_scroll = ctk.CTkScrollableFrame(pantry_pane, corner_radius=8)
        self.pantry_scroll.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        shop_pane = ctk.CTkFrame(body, corner_radius=12)
        shop_pane.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        s_hdr = ctk.CTkFrame(shop_pane, fg_color="transparent")
        s_hdr.pack(fill="x", padx=12, pady=(12, 4))
        ctk.CTkLabel(s_hdr, text="Lista de Cumpărături", font=ctk.CTkFont(size=15, weight="bold")).pack(side="left")
        self.s_week_lbl = ctk.CTkLabel(s_hdr, text="", font=ctk.CTkFont(size=11), text_color="#3B8ED0")
        self.s_week_lbl.pack(side="right")

        s_ctrl = ctk.CTkFrame(shop_pane, fg_color="transparent")
        s_ctrl.pack(fill="x", padx=12, pady=(0, 6))
        ctk.CTkCheckBox(
            s_ctrl,
            text="Scade cămara",
            variable=self.deduct_pantry_var,
            font=ctk.CTkFont(size=11),
            checkbox_width=18,
            checkbox_height=18,
        ).pack(side="left")

        ctk.CTkButton(
            s_ctrl,
            text="Din Plan",
            width=85,
            height=28,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.recalculate_from_plan,
        ).pack(side="right", padx=(4, 0))

        ctk.CTkButton(
            s_ctrl,
            text="Mută bifatele",
            width=105,
            height=28,
            fg_color="#27ae60",
            hover_color="#219653",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.move_checked,
        ).pack(side="right", padx=4)

        ctk.CTkButton(
            s_ctrl,
            text="Copiază",
            width=80,
            height=28,
            fg_color=("gray75", "gray30"),
            font=ctk.CTkFont(size=11),
            command=self.copy_markdown,
        ).pack(side="right", padx=4)

        s_add = ctk.CTkFrame(shop_pane, fg_color="transparent")
        s_add.pack(fill="x", padx=12, pady=(0, 6))
        self.s_name = ctk.CTkEntry(s_add, placeholder_text="Adaugă produs manual...", height=30)
        self.s_name.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.s_qty = ctk.CTkEntry(s_add, placeholder_text="Cant.", width=60, height=30)
        self.s_qty.pack(side="left", padx=4)
        self.s_unit = ctk.CTkEntry(s_add, placeholder_text="Unit", width=65, height=30)
        self.s_unit.pack(side="left", padx=4)
        ctk.CTkButton(s_add, text="+", width=36, height=30, command=self.add_manual_item).pack(side="right")

        self.shop_scroll = ctk.CTkScrollableFrame(shop_pane, corner_radius=8)
        self.shop_scroll.pack(fill="both", expand=True, padx=12, pady=(0, 12))

    def add_pantry_item(self):
        name = self.p_name.get().strip()
        if not name:
            return
        qty_raw = self.p_qty.get().strip()
        try:
            qty_val = float(qty_raw.replace(",", ".")) if qty_raw else None
        except ValueError:
            messagebox.showerror("Eroare", "Cantitatea trebuie să fie numerică.")
            return
        exp = self.p_exp.get().strip()
        if exp:
            try:
                date.fromisoformat(exp)
            except ValueError:
                messagebox.showerror("Eroare", "Data expirării trebuie să fie în format YYYY-MM-DD.")
                return

        upsert_pantry_item(
            self.user["id"],
            name,
            quantity=qty_val,
            unit=self.p_unit.get().strip(),
            category=classify_ingredient_category(name),
            expires_on=exp or None,
        )
        self.p_name.delete(0, "end")
        self.p_qty.delete(0, "end")
        self.p_unit.delete(0, "end")
        self.p_exp.delete(0, "end")
        self.refresh()
        if self.on_pantry_changed:
            self.on_pantry_changed()

    def rescue_expiring_in_ai(self):
        sid, names = build_anti_waste_chat_session(
            self.user["id"],
            user_preferences=self.get_preferences_fn(),
        )
        if not names:
            messagebox.showinfo("Cămară goală", "Adaugă mai întâi câteva ingrediente în Cămară pentru a genera o rețetă anti-risipă!")
            return
        if self.on_open_ai_session:
            self.on_open_ai_session(sid)

    def recalculate_from_plan(self):
        items = rebuild_shopping_list_for_week(
            self.user["id"], self.week_start, deduct_pantry=bool(self.deduct_pantry_var.get())
        )
        self.refresh()
        messagebox.showinfo("Actualizat", f"S-au generat {len(items)} articole din planul săptămânal.")

    def add_manual_item(self):
        name = self.s_name.get().strip()
        if not name:
            return
        qty_raw = self.s_qty.get().strip()
        try:
            qty_val = float(qty_raw.replace(",", ".")) if qty_raw else None
        except ValueError:
            messagebox.showerror("Eroare", "Cantitatea trebuie să fie numerică.")
            return
        add_manual_shopping_item(
            self.user["id"],
            self.week_start,
            name,
            quantity=qty_val,
            unit=self.s_unit.get().strip(),
            category=classify_ingredient_category(name),
        )
        self.s_name.delete(0, "end")
        self.s_qty.delete(0, "end")
        self.s_unit.delete(0, "end")
        self.refresh()

    def move_checked(self):
        moved = move_checked_to_pantry(self.user["id"], self.week_start)
        self.refresh()
        if self.on_pantry_changed:
            self.on_pantry_changed()
        messagebox.showinfo("Mutat în Cămară", f"{moved} articol(e) bifate au fost mutate în Cămara ta!")

    def copy_markdown(self):
        items = list_shopping_items(self.user["id"], self.week_start)
        md = format_shopping_list_markdown(items, self.week_start)
        self.clipboard_clear()
        self.clipboard_append(md)
        messagebox.showinfo("Copiat", "Lista de cumpărături a fost copiată în clipboard!")

    def refresh(self):
        self.s_week_lbl.configure(text=f"Săpt. {self.week_start}")
        self._render_pantry()
        self._render_shopping()

    def _render_pantry(self):
        for w in self.pantry_scroll.winfo_children():
            w.destroy()
        items = list_pantry_items(self.user["id"])
        if not items:
            ctk.CTkLabel(
                self.pantry_scroll,
                text="Cămara este goală. Adaugă ingrediente pentru potriviri automate și alertă de expirare!",
                font=ctk.CTkFont(size=12),
                text_color="gray60",
                wraplength=320,
            ).pack(pady=24)
            return

        today = date.today()
        for it in items:
            card = ctk.CTkFrame(self.pantry_scroll, corner_radius=8)
            card.pack(fill="x", pady=3)
            qty = it.get("quantity")
            qty_str = ""
            if qty is not None:
                qty_str = str(int(qty)) if float(qty).is_integer() else f"{qty:.1f}"
            amt = " ".join(p for p in (qty_str, it.get("unit", "")) if p)
            label = f"{it['name']}" + (f" ({amt})" if amt else "")
            ctk.CTkLabel(card, text=label, font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=10, pady=6)

            exp = it.get("expires_on")
            if exp:
                try:
                    days_left = (date.fromisoformat(exp) - today).days
                    color = "#e74c3c" if days_left <= 2 else ("#f39c12" if days_left <= 5 else "#2ecc71")
                    txt = "Expirat!" if days_left < 0 else (f"Expiră în {days_left}z" if days_left <= 5 else exp)
                except ValueError:
                    color = "gray70"
                    txt = exp
                ctk.CTkLabel(card, text=txt, font=ctk.CTkFont(size=11, weight="bold"), text_color=color).pack(side="left", padx=6)

            ctk.CTkButton(
                card,
                text="✕",
                width=26,
                height=24,
                fg_color="transparent",
                hover_color="#962d22",
                command=lambda iid=it["id"]: [
                    delete_pantry_item(self.user["id"], iid),
                    self.refresh(),
                    self.on_pantry_changed() if self.on_pantry_changed else None,
                ],
            ).pack(side="right", padx=6)

    def _render_shopping(self):
        for w in self.shop_scroll.winfo_children():
            w.destroy()
        items = list_shopping_items(self.user["id"], self.week_start)
        if not items:
            ctk.CTkLabel(
                self.shop_scroll,
                text="Niciun articol în listă. Apasă 'Din Plan' după ce ai adăugat mese în Planificator!",
                font=ctk.CTkFont(size=12),
                text_color="gray60",
                wraplength=320,
            ).pack(pady=24)
            return

        grouped: dict[str, list[dict]] = {}
        for it in items:
            grouped.setdefault(it.get("category") or "Altele", []).append(it)

        for cat in sorted(grouped.keys()):
            ctk.CTkLabel(
                self.shop_scroll,
                text=cat,
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color="#3B8ED0",
            ).pack(anchor="w", padx=6, pady=(8, 2))
            for it in grouped[cat]:
                row = ctk.CTkFrame(self.shop_scroll, corner_radius=6)
                row.pack(fill="x", pady=2, padx=4)
                qty = it.get("quantity")
                qty_str = ""
                if qty is not None:
                    qty_str = str(int(qty)) if float(qty).is_integer() else f"{qty:.1f}"
                amt = " ".join(p for p in (qty_str, it.get("unit", "")) if p)
                text = f"{it['name']}" + (f" — {amt}" if amt else "")
                var = ctk.BooleanVar(value=it["is_checked"])
                chk = ctk.CTkCheckBox(
                    row,
                    text=text,
                    variable=var,
                    font=ctk.CTkFont(size=12),
                    command=lambda iid=it["id"]: [toggle_shopping_item(self.user["id"], iid), self.refresh()],
                )
                chk.pack(side="left", padx=8, pady=5)
                ctk.CTkButton(
                    row,
                    text="✕",
                    width=24,
                    height=22,
                    fg_color="transparent",
                    hover_color="#962d22",
                    command=lambda iid=it["id"]: [delete_shopping_item(self.user["id"], iid), self.refresh()],
                ).pack(side="right", padx=6)
