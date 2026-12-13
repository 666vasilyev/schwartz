:- encoding(utf8).
:- use_module(library(lists)).

% Только добровольно заявленные предпочтения. Психологические профили
% не используются для ранжирования или оценки восприимчивости.
web_social_groups(Rows) :-
    findall(row(G,N), социальные_группы(G,N), Raw), sort(Raw, Sorted),
    findall(_{id:G,name:N}, member(row(G,N),Sorted), Rows).
web_subgroups(G,Rows) :-
    findall(row(S,N), подгруппы_в_группе(G,S,N), Raw), sort(Raw,Sorted),
    findall(_{id:S,name:N},member(row(S,N),Sorted),Rows).

% Используем исходные проверки членства, включая глобальную уникальность
% ID подгруппы и исключение повторного учёта участников.
web_scope(G,-1,People) :- !, члены_группы(G,People).
web_scope(G,S,People) :- члены_подгруппы(G,S,People).
web_members(G,S,Rows) :-
    (web_scope(G,S,People) ->
       findall(_{id:P},member(P,People),Rows)
    ; throw(error(domain_error(однозначное_непустое_членство,G-S),_))).

web_method_rows(G,S,Rows) :-
    (web_scope(G,S,People) -> true ; throw(error(domain_error(членство,G-S),_))),
    length(People,N), минимум_группы(Min),
    (N >= Min -> true ; throw(error(domain_error(минимальная_численность, N-Min),_))),
    порог_веса(T), порог_охвата(H),
    findall(_{id:M,name:D,total:N,accepted:K,sum:Sum,weight:W,coverage:C,
              weight_threshold:T,coverage_threshold:H,min_size:Min,situation_weight:R,status:Status},
       (допустимый_метод(M,D), групповая_оценка(People,M,W,C), W > 0,
        findall(V,(member(P,People),приемлемость(P,M,V)),Vs),
        length(Vs,K), sum_list(Vs,Sum),
        групповая_оценка_ситуация(People,M,R),
        (W >= T, C >= H -> Status='Предпочтительный'; Status='Ниже порога')), Rows).

% Индивидуальная таблица включает все положительные оценки с согласием,
% включая оценки ниже порога предпочтительности. Проверяем членство.
web_person_methods(G,S,P,Rows) :-
    (web_scope(G,S,People), memberchk(P,People) -> true ;
        throw(error(domain_error(участник_выбранной_группы,P),_))),
    порог_веса(T),
    findall(_{id:M,name:D,consent:'Да',preference:V,weight:V,
              weight_threshold:T,situation:SCoef,situation_weight:R,status:Status},
       (допустимый_метод(M,D), приемлемость_ситуация(P,M,V,SCoef,R),
        (V >= T -> Status='Предпочтительный'; Status='Приемлемый')),Rows).

% Таблицы способов: тот же контракт JSON и те же пороги.
web_way_rows(G,S,Rows) :-
    (web_scope(G,S,People) -> true ; throw(error(domain_error(членство,G-S),_))),
    length(People,N), минимум_группы(Min),
    (N >= Min -> true ; throw(error(domain_error(минимальная_численность, N-Min),_))),
    порог_веса(T), порог_охвата(H),
    findall(_{id:M,name:D,total:N,accepted:K,sum:Sum,weight:W,coverage:C,
              weight_threshold:T,coverage_threshold:H,min_size:Min,situation_weight:R,status:Status},
       (допустимый_способ(M,D), групповая_оценка_способа(People,M,W,C), W > 0,
        findall(V,(member(P,People),приемлемость_способа(P,M,V)),Vs),
        length(Vs,K), sum_list(Vs,Sum),
        групповая_оценка_способа_ситуация(People,M,R),
        (W >= T, C >= H -> Status='Предпочтительный'; Status='Ниже порога')), Rows).

% Индивидуальная таблица включает все положительные оценки с согласием,
% включая оценки ниже порога предпочтительности. Проверяем членство.
web_person_ways(G,S,P,Rows) :-
    (web_scope(G,S,People), memberchk(P,People) -> true ;
        throw(error(domain_error(участник_выбранной_группы,P),_))),
    порог_веса(T),
    findall(_{id:M,name:D,consent:'Да',preference:V,weight:V,
              weight_threshold:T,situation:SCoef,situation_weight:R,status:Status},
       (допустимый_способ(M,D), приемлемость_способа_ситуация(P,M,V,SCoef,R),
        (V >= T -> Status='Предпочтительный'; Status='Приемлемый')),Rows).
