.pragma library
function act(n, role, label, say, take, risk, suggested) { return { role: role, label: label, say: say, take: take, risk: risk || "green", suggested: !!suggested }; }
function todos(lang) {
    const names = ["uno","dos","tres","cuatro","cinco","seis","siete","ocho","nueve","diez","once","doce"];
    const data = [["Pagar el arriendo","over","ayer 9:00",null],["Llamar a la notaría","today","10:00",null],["Revisar el horno","today","18:30",null],
        ["Factura de noviembre","tomorrow","mañana 9:00","mail.thread"],["Enviar el informe trimestral a contabilidad antes del cierre","tomorrow","mañana 9:00",null],
        ["Renovar el pasaporte","week","vie 9:00",null],["Cita con el dentista","week","sáb 11:00",null],["Propuesta de diseño","later","8 dic","mail.thread"],
        ["Comprar leche","none",null,null],["Devolver el libro","none",null,null],["Cambiar el filtro del agua","none",null,null],["Cancelar la suscripción","none",null,null]];
    return { id: 4, intent: "todo_list", lang: lang || "es", count: 12, seconds: 300, panel: "muéstralos todos",
        sections: [{key:"over",label:"Vencidos"},{key:"today",label:"Hoy"},{key:"tomorrow",label:"Mañana"},{key:"week",label:"Esta semana"},{key:"later",label:"Más adelante"},{key:"none",label:"Sin fecha"}],
        items: data.map((d, i) => ({ n: i + 1, label: d[0], kind: "todo.item@orfeo", section: d[1], need: "do", important: d[1] === "over", due: d[2], from: null, origin: d[3], glance: null, acted: null,
            pick: "la " + names[i],
            actions: [act(i+1,"done","Hecho","hecho","la " + names[i] + " hecha","green",true), act(i+1,"later","Mañana","mañana","la " + names[i] + " para mañana","green",false)] })) };
}
function mail() {
    const names = ["uno","dos","tres","cuatro","cinco","seis","siete","ocho"];
    const data = [["¿Puedes revisar el contrato antes del viernes?","asks","respond",true,"Laura: Te adjunto la versión final; necesito tu visto bueno…"],
        ["Renovación del arriendo 2027","asks","decide",true,"Confírmanos si renuevas por un año o por seis meses."],
        ["Fotos del viaje","asks","respond",false,null],["Notas de la reunión del martes","read","read",false,"Resumen de decisiones y próximos pasos."],
        ["Python 3.15: lo nuevo","read","read",false,null],["Tu extracto de noviembre está listo","notice","none",false,null],
        ["Tu pedido fue enviado","notice","none",false,null],["Ofertas de Navidad para viajar","notice","none",false,null]];
    return { id: 5, intent: "mail_unread", lang: "es", count: 23, seconds: 300, panel: "muéstralos todos",
        sections: [{key:"asks",label:"Te piden algo"},{key:"read",label:"Para leer"},{key:"notice",label:"Avisos"}],
        items: data.map((d, i) => ({ n: i + 1, label: d[0], kind: "mail.thread@mailspring", section: d[1], need: d[2], important: d[3], due: null, from: i === 2 ? "Carlos Ruiz" : null, origin: null, glance: d[4], acted: null,
            pick: "la " + names[i],
            actions: [act(i+1,"read","Ábrelo","ábrelo","la " + names[i] + " ábrela","green",true), act(i+1,"later","Más tarde","más tarde","la " + names[i] + " para mañana","green",false)] })) };
}
