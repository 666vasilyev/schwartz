% ЭТОТ ФАЙЛ НЕ ИСПОЛЬЗУЕТСЯ мостом (app/infrastructure/clients/prolog_client.py).
%
% Изначально это был файл-обёртка вида main.pl (:- consult(...) на каждый файл
% базы). Экспериментально подтверждено: при загрузке через один -s base.pl, а
% затем отдельным -s — файл с динамическими фактами (группы/подгруппы/участники),
% часть предикатов (включая факты членства и web_method_rows/3) становится
% "Unknown procedure" при вызове через -g, хотя current_predicate/1 их находит —
% похоже на особенность разрешения модуля при повторной загрузке после
% rules_comm_methods.pl (которая делает use_module('risks.pl')/('risks_sp.pl')).
%
% Надёжный обход — склеить все нужные .pl (статику + сгенерированные факты) в
% ОДИН физический файл и загрузить его одним -s; именно так делает
% prolog_client.py (см. _STATIC_BEFORE_FACTS/_RULES_FILE и _combined_source
% там же) — порядок внутри склейки: mark_i, mark_p, web_rules, kategorii_lemm,
% kod_kat_potr, kod_kat_values, methods_web, <сгенерированные факты>,
% rules_comm_methods (как в оригинальном main.pl поставки: methods_web.pl
% должен идти раньше rules_comm_methods.pl).
%
% Файл оставлен как документация решения, сам не consult'ится ничем.
